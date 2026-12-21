"""Simulador em modo servico: executa as transmissoes pedidas pela interface.

Os comandos (start, inject, stop) chegam pelo topico simulation-commands, e o andamento volta pela API. O
simulador nao acessa o banco. Uma transmissao por vez, em um laco so: comandos e envios nunca se cruzam.

Injecao: a simulacao continua a mesma, com o mesmo id. So mudam os valores da janela do evento, que comeca na
proxima medicao ainda nao enviada, e o evento entra no gabarito antes da primeira medicao alterada.
"""

import json
import logging
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

import httpx
from confluent_kafka import KafkaError, Message
from pydantic import Field, ValidationError

from network_simulator.config import EventType, Severity, SimulationConfig, StrictModel, parse_config
from network_simulator.dataset import Dataset, isoformat
from network_simulator.errors import SimulatorError
from network_simulator.publisher import StoredDataset, register
from network_simulator.streaming import TOPIC, end_marks, event_message

logger = logging.getLogger("network_simulator.service")

COMMANDS_TOPIC = "simulation-commands"
REPORT_SECONDS = 2.0
POLL_SECONDS = 0.2
EVENT_LABELS = {
    EventType.CONGESTION: "congestionamento",
    EventType.INTERFERENCE: "interferência",
    EventType.OUTAGE: "queda da célula",
    EventType.BACKHAUL_DEGRADATION: "degradação de backhaul",
}


class Start(StrictModel):
    type: Literal["start"]
    session_id: str
    name: str = Field(min_length=1, max_length=80)
    speed: float = Field(gt=0)
    hours: float = Field(gt=0, le=72)


class Inject(StrictModel):
    type: Literal["inject"]
    session_id: str
    cell_code: str
    event_type: EventType
    severity: Severity
    duration_minutes: int = Field(gt=0)


class Stop(StrictModel):
    type: Literal["stop"]
    session_id: str


COMMANDS = {"start": Start, "inject": Inject, "stop": Stop}


def live_config(base: SimulationConfig, start: datetime, command: Start) -> SimulationConfig:
    """A rede do artefato, sem as degradacoes dela. O nome leva o id da sessao: cada uma e outra simulacao."""
    content = base.model_dump(mode="json") | {
        "scenario": f"{command.name} ({command.session_id[:8]})",
        "start": isoformat(start),
        "duration_days": max(1, -(-int(command.hours * 60) // 1440)),
        "events": {"explicit": [], "random": []},
    }
    return parse_config(content)


class LiveRun:
    """Os dados de uma transmissao e a posicao dela. Sem rede e sem relogio."""

    def __init__(self, config: SimulationConfig, hours: float) -> None:
        self.dataset = Dataset(config)
        self.run_id = self.dataset.run_id
        self.next = 0  # proximo instante a enviar
        self.steps = min(config.steps, max(1, int(timedelta(hours=hours) / config.interval)))
        self._rows = self._by_step(config.cells.codes)

    @property
    def config(self) -> SimulationConfig:
        return self.dataset.config

    @property
    def finished(self) -> bool:
        return self.next >= self.steps

    def instant(self, step: int) -> datetime:
        return self.config.start + step * self.config.interval

    def _by_step(self, codes: list[str]) -> dict[str, dict[int, dict[str, Any]]]:
        rows = {}
        for code, table in zip(self.config.cells.codes, self.dataset.metrics(), strict=True):
            if code in codes:
                rows[code] = {
                    (row["timestamp"] - self.config.start) // self.config.interval: row
                    for row in table.to_pylist()
                }
        return rows

    def take(self) -> list[dict[str, Any]]:
        """As medicoes do proximo instante. Celula com medicao ausente nao tem linha."""
        events = [
            {**row, "timestamp": isoformat(row["timestamp"])}
            for rows in self._rows.values()
            if (row := rows.get(self.next)) is not None
        ]
        self.next += 1
        return events

    def plan(self, command: Inject) -> tuple[Dataset, dict[str, Any]]:
        """O dataset com a degradacao e o evento do gabarito. Nada muda ate apply()."""
        steps = -(-timedelta(minutes=command.duration_minutes) // self.config.interval)
        end = min(self.next + steps, self.steps)
        if end - self.next < 2:
            raise SimulatorError("A simulação está no fim: não há tempo para a degradação")
        event = {
            **command.model_dump(mode="json", include={"cell_code", "event_type", "severity"}),
            "started_at": isoformat(self.instant(self.next)),
            "ended_at": isoformat(self.instant(end)),
        }
        content = self.config.model_dump(mode="json")
        explicit = [*content["events"]["explicit"], event]
        config = parse_config(content | {"events": {**content["events"], "explicit": explicit}})
        changed = Dataset(config, identity=self.run_id)
        (key,) = [
            item
            for item in changed.answer_key()
            if (item["cell_code"], item["started_at"]) == (event["cell_code"], event["started_at"])
        ]
        return changed, key

    def apply(self, changed: Dataset, cell_code: str) -> None:
        self.dataset = changed
        self._rows |= self._by_step([cell_code])


class Session:
    """Uma transmissao em andamento: ritmo, envio e avisos a API."""

    def __init__(self, command: Start, run: LiveRun, service: "Service") -> None:
        self.command, self.run, self._service = command, run, service
        self._path = f"/simulation-sessions/{command.session_id}/progress"
        self._sent = 0
        self._failures: list[str] = []
        self._began = service.clock()
        self._reported = 0.0

    def open(self) -> None:
        """Registra a simulacao e assume a sessao. A API recusa se ela ja terminou."""
        client = self._service.client
        dataset = self.run.dataset
        self._request("PUT", self._path, json={"status": "RUNNING"})
        manifest = dataset.manifest([], 0)
        register(StoredDataset(manifest, [], []), client, create_cells=True, report=logger.info)
        content = {
            "status": "RUNNING",
            "simulation_run_id": str(self.run.run_id),
            "cell_codes": self.run.config.cells.codes,
        }
        self._request("PUT", self._path, json=content)
        self._began = self._reported = self._service.clock()

    def wait(self) -> float:
        """Segundos ate a proxima medicao."""
        due = self._began + self.run.next * self.run.config.interval.total_seconds() / self.command.speed
        return max(0.0, due - self._service.clock())

    def tick(self) -> None:
        while not self.run.finished and self.wait() == 0:
            for event in self.run.take():
                self._produce(**event_message(event))
                self._sent += 1
        self._service.producer.poll(0)
        self._check()
        if self._service.clock() - self._reported >= REPORT_SECONDS:
            self._report("RUNNING")

    def inject(self, command: Inject) -> None:
        try:
            changed, event = self.run.plan(command)
            # O gabarito vem antes dos dados: se a API falhar, nada foi alterado.
            self._request("POST", f"/simulations/{self.run.run_id}/events", json={"events": [event]})
        except SimulatorError as exc:
            logger.warning("Injeção recusada: %s", exc)
            self._report("RUNNING", f"Injeção recusada: {exc}")
            return
        self.run.apply(changed, command.cell_code)
        start = datetime.fromisoformat(event["started_at"]).astimezone(ZoneInfo(self.run.config.timezone))
        text = f"{EVENT_LABELS[command.event_type]} em {command.cell_code} a partir de {start:%d/%m/%Y %H:%M}"
        logger.info("Injetado: %s", text)
        self._report("RUNNING", f"Injetado: {text}")

    def close(self, status: str, message: str | None = None) -> None:
        """Marca de fim em todas as particoes, para o detector concluir a analise, e o aviso final."""
        try:
            for mark in end_marks(self._service.producer, self._service.topic, self.run.run_id):
                self._produce(**mark)
            if self._service.producer.flush(30):
                raise SimulatorError("o Kafka não confirmou o fim da transmissão")
            self._check()
        except SimulatorError as exc:
            status, message = "FAILED", str(exc)
        self._report(status, message)
        logger.info("Sessão %s: %s, %d medições", self.command.session_id, status, self._sent)

    def _produce(self, **message: Any) -> None:
        def delivered(error: KafkaError | None, _: Message) -> None:
            if error is not None:
                self._failures.append(error.str())

        while True:
            try:
                self._service.producer.produce(self._service.topic, on_delivery=delivered, **message)
                return
            except BufferError:
                self._service.producer.poll(0.5)

    def _check(self) -> None:
        if self._failures:
            raise SimulatorError(f"medições não entregues ao Kafka: {self._failures[0]}")

    def _report(self, status: str, message: str | None = None) -> None:
        """Uma API fora do ar nao interrompe os dados. A recusa (409) interrompe: a sessao ja terminou."""
        self._reported = self._service.clock()
        content = {"status": status, "sent": self._sent}
        if self.run.next:
            content["data_time"] = isoformat(self.run.instant(self.run.next - 1))
        if message:
            content["message"] = message[:2000]
        try:
            response = self._service.client.put(self._path, json=content)
        except (httpx.HTTPError, SimulatorError) as exc:
            logger.warning("Andamento não informado: %s", exc)
            return
        if response.status_code in (404, 409) and status == "RUNNING":
            raise SessionClosed(_error_text(response))
        if not response.is_success:
            logger.warning("Andamento recusado: %s", _error_text(response))

    def _request(self, method: str, path: str, **options: Any) -> None:
        try:
            response = self._service.client.request(method, path, **options)
        except httpx.HTTPError as exc:
            raise SimulatorError(f"API indisponível: {exc}") from exc
        if not response.is_success:
            raise SimulatorError(_error_text(response))


class SessionClosed(SimulatorError):
    """A API encerrou a sessao."""


class Service:
    def __init__(
        self,
        base: SimulationConfig,
        start: datetime,
        client: httpx.Client,
        producer: Any,
        *,
        topic: str = TOPIC,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.base, self.start, self.client, self.producer = base, start, client, producer
        self.topic, self.clock = topic, clock
        self.session: Session | None = None

    def run(self, consumer: Any, stopping: threading.Event) -> None:
        while not stopping.is_set():
            timeout = min(POLL_SECONDS, self.session.wait()) if self.session else POLL_SECONDS
            message = consumer.poll(timeout)
            if message is not None:
                if message.error() is None:
                    self.handle(message.value())
                elif message.error().fatal():
                    raise SimulatorError(f"Kafka: {message.error().str()}")
                else:
                    logger.warning("Kafka: %s", message.error().str())
            self.tick()
        if self.session:
            self.session.close("FAILED", "O simulador foi encerrado")

    def tick(self) -> None:
        if self.session is None:
            return
        try:
            self.session.tick()
            if self.session.run.finished:
                self._close("COMPLETED")
        except SimulatorError as exc:
            self._close("FAILED", str(exc))

    def handle(self, value: bytes | None) -> None:
        """Um comando invalido, ou de outra sessao, e registrado e ignorado."""
        try:
            content = json.loads(value or b"")
            command = COMMANDS[content["type"]].model_validate(content)
        except (ValueError, KeyError, TypeError, ValidationError) as exc:
            logger.warning("Comando ignorado: %r", exc)
            return
        try:
            if isinstance(command, Start):
                self._start(command)
            elif self.session is None or self.session.command.session_id != command.session_id:
                logger.warning("Comando %s de uma sessão que não está em andamento", command.type)
                if isinstance(command, Stop):
                    self._notify(command.session_id, "STOPPED")
            elif isinstance(command, Inject):
                self.session.inject(command)
            else:
                self._close("STOPPED")
        except SimulatorError as exc:
            self._close("FAILED", str(exc))

    def _start(self, command: Start) -> None:
        if self.session:
            if self.session.command.session_id == command.session_id:
                return  # comando entregue duas vezes
            # A API so permite uma sessao ativa: a daqui ja foi encerrada la.
            self._close("FAILED", "Substituída por outra sessão")
        try:
            session = Session(
                command, LiveRun(live_config(self.base, self.start, command), command.hours), self
            )
            session.open()
        except SimulatorError as exc:
            logger.warning("Sessão %s não iniciada: %s", command.session_id, exc)
            self._notify(command.session_id, "FAILED", str(exc))
            return
        self.session = session
        logger.info("Sessão %s: simulação %s a %gx", command.session_id, session.run.run_id, command.speed)

    def _notify(self, session_id: str, status: str, message: str | None = None) -> None:
        """Aviso de uma sessao que nao chegou a comecar."""
        content = {"status": status} | ({"message": message[:2000]} if message else {})
        try:
            self.client.put(f"/simulation-sessions/{session_id}/progress", json=content)
        except (httpx.HTTPError, SimulatorError) as exc:
            logger.warning("Aviso não entregue: %s", exc)

    def _close(self, status: str, message: str | None = None) -> None:
        session, self.session = self.session, None
        if session:
            session.close(status, message)


def _error_text(response: httpx.Response) -> str:
    try:
        return response.json()["error"]["message"]
    except (ValueError, KeyError, TypeError):
        return f"a API respondeu {response.status_code}"

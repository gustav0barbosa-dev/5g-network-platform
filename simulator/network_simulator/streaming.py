"""Transmite um dataset gerado para o Kafka, no ritmo escolhido.

O simulador registra a simulacao e o gabarito pela API antes do primeiro evento, como no envio em lote.
Depois do ultimo, grava em cada particao uma marca de fim: sem ela, o detector esperaria mais dados sempre.
"""

import json
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute
import pyarrow.csv
import pyarrow.parquet
import yaml
from confluent_kafka import KafkaError, KafkaException, Producer
from pydantic import Field, ValidationError

from network_simulator.config import EventType, Severity, SimulationConfig, StrictModel, parse_config
from network_simulator.dataset import Dataset, isoformat
from network_simulator.errors import SimulatorError
from network_simulator.publisher import StoredDataset

TOPIC = "network-metrics"
# Cabecalhos da marca de fim, uma mensagem sem valor. Os mesmos nomes sao lidos pelo backend e pelo analytics.
END_OF_STREAM = "end-of-stream"
SPEEDS = {"realtime": 1.0, "max": None}
DELIVERY_TIMEOUT_SECONDS = 60


class InjectedEvent(StrictModel):
    """Degradacao contada a partir do primeiro instante transmitido."""

    cell_code: str
    event_type: EventType
    severity: Severity
    after_minutes: int = Field(ge=0)
    duration_minutes: int = Field(gt=0)


class Injection(StrictModel):
    """Cenario aplicado sobre um dataset existente, para a degradacao surgir durante a transmissao."""

    scenario: str = Field(min_length=1, max_length=100)
    keep_events: bool = Field(default=True, description="False: so as degradacoes deste cenario")
    events: tuple[InjectedEvent, ...] = Field(min_length=1)


@dataclass(frozen=True)
class Chaos:
    """Defeitos de entrega, para testar quem consome. Fracoes dos eventos."""

    duplicate: float = 0.0
    delay: float = 0.0
    delay_minutes: int = 10
    out_of_order: float = 0.0
    seed: int = 0


def load_injection(path: Path) -> Injection:
    try:
        return Injection.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except ValidationError as exc:
        problems = [
            f"  {'.'.join(str(part) for part in error['loc']) or '(raiz)'}: {error['msg']}"
            for error in exc.errors()
        ]
        raise SimulatorError("\n".join([f"Cenário inválido em {path}:", *problems])) from exc
    except (yaml.YAMLError, ValueError) as exc:
        raise SimulatorError(f"YAML inválido em {path}: {exc}") from exc


def inject(config: SimulationConfig, injection: Injection, start: datetime) -> Dataset:
    """O mesmo dataset com degradacoes a mais. Fora da janela delas, nenhum valor muda.

    E outra simulacao, com outro id: o gabarito registrado e sempre o dos dados transmitidos.
    """
    content = config.model_dump(mode="json")
    events = content["events"] if injection.keep_events else {"explicit": [], "random": []}
    added = [
        {
            **event.model_dump(mode="json", include={"cell_code", "event_type", "severity"}),
            "started_at": isoformat(start + timedelta(minutes=event.after_minutes)),
            "ended_at": isoformat(start + timedelta(minutes=event.after_minutes + event.duration_minutes)),
        }
        for event in injection.events
    ]
    events = {**events, "explicit": [*events["explicit"], *added]}
    return Dataset(parse_config({**content, "scenario": injection.scenario, "events": events}))


def stored_config(dataset: StoredDataset) -> SimulationConfig:
    return parse_config(dataset.manifest["config"], source="manifest.json")


class Transmission:
    """Os eventos de um periodo do dataset, agrupados pelo instante em que cada um deve ser enviado."""

    def __init__(
        self,
        dataset: StoredDataset,
        *,
        start: datetime | None = None,
        hours: float | None = None,
        chaos: Chaos | None = None,
    ) -> None:
        self.run_id = dataset.manifest["simulation_run_id"]
        self.interval = timedelta(minutes=dataset.manifest["config"]["interval_minutes"])
        table = pa.concat_tables([_read(path) for path in dataset.files])
        table = table.sort_by([("timestamp", "ascending"), ("cell_code", "ascending")])
        if start or hours:
            first = start or datetime.fromisoformat(dataset.manifest["started_at"])
            time_column = table["timestamp"]
            kept = pa.compute.greater_equal(time_column, pa.scalar(first, time_column.type))
            if hours:
                last = pa.scalar(first + timedelta(hours=hours), time_column.type)
                kept = pa.compute.and_(kept, pa.compute.less(time_column, last))
            table = table.filter(kept)
        if not table.num_rows:
            raise SimulatorError("Não há medições no período escolhido")
        self.table = table.combine_chunks()
        instants = self.table["timestamp"].cast(pa.int64()).to_numpy()
        self.first = int(instants[0])
        # Uma linha de envio por evento: (instante de envio, linha da tabela).
        self._send_at, self._rows = self._schedule(instants, chaos or Chaos())

    def __len__(self) -> int:
        return self._rows.size

    def _schedule(self, instants: np.ndarray, chaos: Chaos) -> tuple[np.ndarray, np.ndarray]:
        step = int(self.interval.total_seconds() * 1e6)
        rng = np.random.default_rng(chaos.seed)
        size, rows = instants.size, np.arange(instants.size)
        steps = int(chaos.delay_minutes * 60e6) // step
        if steps < 1 and (chaos.delay or chaos.duplicate):
            raise SimulatorError("O atraso precisa ser de pelo menos um intervalo de medição")
        send_at = instants.copy()
        # Um intervalo de atraso poe a medicao depois da seguinte da mesma celula.
        send_at[rng.random(size) < chaos.out_of_order] += step
        late = rng.random(size) < chaos.delay
        send_at[late] = instants[late] + steps * step
        repeated = np.flatnonzero(rng.random(size) < chaos.duplicate)
        again = instants[repeated] + rng.integers(0, steps + 1, repeated.size) * step
        send_at, rows = np.concatenate([send_at, again]), np.concatenate([rows, repeated])
        # No mesmo envio, os do proprio instante vao antes dos atrasados.
        order = np.lexsort((-instants[rows], send_at))
        return send_at[order], rows[order]

    def batches(self) -> Iterator[tuple[int, list[dict[str, Any]]]]:
        """(microssegundos desde o inicio, eventos a enviar)."""
        limits = np.flatnonzero(np.diff(self._send_at)) + 1
        for start, end in zip([0, *limits], [*limits, self._send_at.size], strict=True):
            rows = self.table.take(pa.array(self._rows[start:end])).to_pylist()
            yield int(self._send_at[start]) - self.first, [_event(row) for row in rows]


def _read(path: Path) -> pa.Table:
    if path.suffix == ".parquet":
        return pa.parquet.read_table(path)
    table = pa.csv.read_csv(
        path, convert_options=pa.csv.ConvertOptions(column_types={"schema_version": pa.string()})
    )
    position = table.column_names.index("timestamp")
    return table.set_column(position, "timestamp", table["timestamp"].cast(pa.timestamp("us", tz="UTC")))


def _event(row: dict[str, Any]) -> dict[str, Any]:
    return {**row, "timestamp": isoformat(row["timestamp"])}


def make_producer(servers: str) -> Producer:
    return Producer(
        {
            "bootstrap.servers": servers,
            # Confirmacao do broker e numero de sequencia: uma nova tentativa nao duplica nem troca a ordem.
            "enable.idempotence": True,
            "acks": "all",
            "delivery.timeout.ms": DELIVERY_TIMEOUT_SECONDS * 1000,
            "compression.type": "lz4",
            "linger.ms": 20,
        },
        logger=None,
    )


def stream(
    transmission: Transmission,
    producer: Producer,
    *,
    topic: str = TOPIC,
    speed: float | None = None,
    report: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, float]:
    """Envia tudo e so termina depois de o broker confirmar cada evento. speed None: sem espera."""
    failures: list[str] = []

    def delivered(error: KafkaError | None, _message) -> None:
        if error is not None:
            failures.append(error.str())

    marks = end_marks(producer, topic, transmission.run_id)  # antes de tudo: confere se o topico existe
    began = time.monotonic()
    sent = 0
    reported = began
    for offset, events in transmission.batches():
        if speed is not None and (wait := began + offset / 1e6 / speed - time.monotonic()) > 0:
            _flush(producer, failures)
            sleep(wait)
        for event in events:
            _produce(producer, topic, **event_message(event), on_delivery=delivered)
        sent += len(events)
        producer.poll(0)
        _check(failures)
        if time.monotonic() - reported >= 10:
            reported = time.monotonic()
            report(f"{sent} de {len(transmission)} eventos, simulação em {events[0]['timestamp']}")
    _flush(producer, failures)
    seconds = time.monotonic() - began
    for mark in marks:
        _produce(producer, topic, **mark, on_delivery=delivered)
    _flush(producer, failures)
    rate = sent / seconds if seconds else float("inf")
    report(f"{sent} eventos confirmados em {seconds:.1f} s ({rate:.0f} por segundo)")
    return {"sent": sent, "seconds": seconds}


def event_message(event: dict[str, Any]) -> dict[str, bytes]:
    return {"value": json.dumps(event, separators=(",", ":")).encode(), "key": event["cell_code"].encode()}


def end_marks(producer: Producer, topic: str, run_id: object) -> list[dict[str, Any]]:
    """Uma marca de fim por particao."""
    headers = [("type", END_OF_STREAM.encode()), ("simulation_run_id", str(run_id).encode())]
    return [{"partition": partition, "headers": headers} for partition in _partitions(producer, topic)]


def _partitions(producer: Producer, topic: str) -> list[int]:
    try:
        found = producer.list_topics(topic, timeout=15).topics[topic]
    except KafkaException as exc:
        raise SimulatorError(f"Não foi possível acessar o Kafka: {exc.args[0].str()}") from exc
    if found.error is not None:
        raise SimulatorError(f"Tópico {topic}: {found.error.str()}")
    return sorted(found.partitions)


def _produce(producer: Producer, topic: str, **message: Any) -> None:
    while True:
        try:
            producer.produce(topic, **message)
            return
        except BufferError:  # fila local cheia: espera o broker confirmar uma parte
            producer.poll(0.5)


def _flush(producer: Producer, failures: list[str]) -> None:
    remaining = producer.flush(DELIVERY_TIMEOUT_SECONDS + 5)
    _check(failures)
    if remaining:
        raise SimulatorError(f"{remaining} eventos sem confirmação do Kafka. Rode de novo: é seguro")


def _check(failures: list[str]) -> None:
    if failures:
        raise SimulatorError(
            f"{len(failures)} eventos não entregues ao Kafka: {failures[0]}. Rode de novo: é seguro"
        )

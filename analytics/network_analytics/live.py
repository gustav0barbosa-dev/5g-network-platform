"""Processo de deteccao continua: le network-metrics, mantem o estado e publica em analysis-results.

Uma unica instancia: o risco de um alerta depende das outras celulas da regiao, e por isso todas as particoes
precisam chegar ao mesmo processo.

Reinicio: o estado e gravado junto com os offsets que ele ja inclui. Ao voltar, o processo rele so o que veio
depois. Os passos refeitos sao identicos, e o backend os reconhece. Sem estado, rele o topico inteiro e chega
ao mesmo resultado.
"""

import json
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from confluent_kafka import OFFSET_BEGINNING, Consumer, KafkaError, KafkaException, Producer, TopicPartition

from network_analytics.dataset import Manifest, _parse_instant
from network_analytics.errors import AnalyticsError
from network_analytics.operational import Operational, reference_document
from network_analytics.publisher import publish_reference
from network_analytics.streaming import RunDetector, check_supported, parse_event

logger = logging.getLogger("network_analytics.stream")

# Os mesmos nomes gravados pelo simulador na marca de fim.
END_OF_STREAM = b"end-of-stream"
STATE_FORMAT = 1
SAVE_SECONDS = 10
REPORT_SECONDS = 30
# Espera por uma particao ou celula muda antes de seguir sem ela, com o topico ja lido ate o fim.
STALL_SECONDS = 30
# Por quanto tempo uma simulacao desconhecida e ignorada antes de consultar a API de novo.
UNKNOWN_SECONDS = 30
DELIVERY_SECONDS = 60


@dataclass(frozen=True)
class Options:
    servers: str
    metrics_topic: str
    results_topic: str
    group: str
    state: Path
    tolerance: int  # microssegundos


class Simulations:
    """Periodo, fuso e celulas de cada simulacao, pela API. O gabarito fica em outro endpoint, nunca lido."""

    def __init__(self, client: httpx.Client, stopping: threading.Event) -> None:
        self._client, self._stopping = client, stopping

    def __call__(self, run_id: str) -> Manifest | None:
        """None se a simulacao nao existe ou se o processo esta parando."""
        while not self._stopping.is_set():
            try:
                response = self._client.get(f"/simulations/{run_id}")
                if response.status_code == 404:
                    return None
                response.raise_for_status()
                return manifest_from(response.json())
            except httpx.HTTPError as exc:
                # Sem a API nao ha como avaliar, e descartar os dados os perderia.
                logger.warning("API indisponível, nova tentativa em 5 s: %s", exc)
                self._stopping.wait(5)
        return None


def manifest_from(simulation: dict[str, Any]) -> Manifest:
    try:
        config = simulation["parameters"]["config"]
        prefix, count = config["cells"]["prefix"], int(config["cells"]["count"])
        return Manifest(
            simulation_run_id=str(simulation["id"]),
            timezone=str(config["timezone"]),
            interval_minutes=int(config["interval_minutes"]),
            start=_parse_instant(simulation["started_at"]),
            end=_parse_instant(simulation["finished_at"]),
            cells=tuple(sorted(f"{prefix}-{number:03d}" for number in range(1, count + 1))),
            files=(),
            total_rows=0,
            region=str(config["region"]["name"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise AnalyticsError(
            f"Simulação {simulation.get('id')} sem a configuração esperada: {exc!r}"
        ) from exc


class Router:
    """Separa as mensagens por simulacao e junta os passos que cada uma produz."""

    def __init__(
        self,
        operational: Operational,
        tolerance: int,
        find: Callable[[str], Manifest | None],
        started: Callable[[Manifest], None] = lambda _: None,
    ) -> None:
        check_supported(operational)
        self.operational, self.tolerance, self._find = operational, tolerance, find
        self._started = started
        self.partitions: set[int] = set()
        self.offsets: dict[int, int] = {}
        self.runs: dict[str, RunDetector] = {}
        self.closed: dict[str, dict[str, int]] = {}
        self.invalid = 0
        self._unknown: dict[str, float] = {}  # simulacao: quando consultar de novo
        self._behind_since: dict[str, float] = {}

    def add(self, partition: int, offset: int, value: bytes | None, headers: dict[str, bytes]) -> None:
        if headers.get("type") == END_OF_STREAM:
            run = self._run(headers.get("simulation_run_id", b"").decode(errors="replace"))
            if run is not None:
                run.end(partition)
        elif (item := parse_event(value)) is None:
            self.invalid += 1
        elif item.run_id is not None and (run := self._run(item.run_id)) is not None:
            run.add(partition, item)
        # Sem simulacao nao ha periodo nem fuso conhecidos: a medicao so e gravada pelo backend.
        self.offsets[partition] = offset + 1

    def _run(self, run_id: str) -> RunDetector | None:
        if run := self.runs.get(run_id):
            return run
        if run_id in self.closed:
            self.closed[run_id]["ignored"] = self.closed[run_id].get("ignored", 0) + 1
            return None
        if time.monotonic() < self._unknown.get(run_id, 0):
            return None
        reason = "não está registrada na API"
        try:
            if manifest := self._find(run_id):
                run = self.runs[run_id] = RunDetector(self.operational, manifest, self.tolerance)
                logger.info("Simulação %s: análise %s iniciada", run_id, run.analysis_id)
                self._started(manifest)
                return run
        except AnalyticsError as exc:
            reason = str(exc)
        logger.warning("Simulação %s ignorada: %s", run_id, reason)
        self._unknown[run_id] = time.monotonic() + UNKNOWN_SECONDS
        return None

    def advance(self, *, caught_up: bool) -> list[tuple[str, dict]]:
        """(id da analise, mensagem) de tudo o que ja da para avaliar."""
        messages = []
        for run_id, run in list(self.runs.items()):
            finished = run.finished(self.partitions)
            stalled = self._stalled(run_id, run, caught_up)
            entries = run.finish() if finished else run.advance(run.frontier(stalled=stalled))
            messages += [
                (run.analysis_id, {"type": "anomaly", "analysis": {**run.header, "anomalies": [entry]}})
                for entry in entries
            ]
            if finished:
                message = {"type": "completed", "analysis": {**run.header, "anomalies": []}}
                messages.append((run.analysis_id, message))
                self.closed[run_id] = dict(self.runs.pop(run_id).counts)
                logger.info("Simulação %s concluída: %s", run_id, _format(self.closed[run_id]))
        return messages

    def _stalled(self, run_id: str, run: RunDetector, caught_up: bool) -> bool:
        if not run.behind or not caught_up:
            self._behind_since.pop(run_id, None)
            return False
        return time.monotonic() - self._behind_since.setdefault(run_id, time.monotonic()) > STALL_SECONDS

    def save(self, path: Path) -> None:
        """Um arquivo, trocado de uma vez: uma queda no meio da gravacao deixa o anterior inteiro."""
        arrays, runs = {}, []
        for position, run in enumerate(self.runs.values()):
            meta, content = run.save()
            runs.append(meta)
            arrays |= {f"{position}/{name}": value for name, value in content.items()}
        meta = {
            "format": STATE_FORMAT,
            "artifact_sha256": self.operational.sha256,
            "offsets": list(self.offsets.items()),
            "invalid": self.invalid,
            "closed": self.closed,
            "runs": runs,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        with temporary.open("wb") as file:
            np.savez(file, meta=np.array(json.dumps(meta)), **arrays)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)

    def load(self, path: Path) -> bool:
        if not path.is_file():
            return False
        try:
            with np.load(path, allow_pickle=False) as file:
                meta = json.loads(str(file["meta"]))
                arrays = {name: file[name] for name in file.files if name != "meta"}
            if meta["format"] != STATE_FORMAT or meta["artifact_sha256"] != self.operational.sha256:
                logger.warning(
                    "Estado de outro artefato ou versão descartado: o tópico será relido do início"
                )
                return False
            for position, content in enumerate(meta["runs"]):
                prefix = f"{position}/"
                own = {name.removeprefix(prefix): a for name, a in arrays.items() if name.startswith(prefix)}
                run = RunDetector.load(self.operational, self.tolerance, content, own)
                self.runs[run.manifest.simulation_run_id] = run
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise AnalyticsError(f"{path}: estado ilegível ({exc!r}). Apague-o para reler o tópico") from exc
        self.offsets = {int(partition): offset for partition, offset in meta["offsets"]}
        self.invalid, self.closed = meta["invalid"], meta["closed"]
        return True


def run_stream(
    operational: Operational, client: httpx.Client, options: Options, stopping: threading.Event
) -> None:
    """Roda ate `stopping`. O estado e gravado na saida, e nenhuma avaliacao fica pela metade."""

    def started(manifest: Manifest) -> None:
        # So alimenta os graficos: uma falha aqui nao pode parar a deteccao.
        try:
            if document := reference_document(operational, manifest.cells):
                publish_reference(document, client)
        except AnalyticsError as exc:
            logger.warning("Faixa esperada não publicada: %s", exc)

    router = Router(operational, options.tolerance, Simulations(client, stopping), started)
    path = options.state / "state.npz"
    resumed = router.load(path)
    consumer = Consumer(
        {
            "bootstrap.servers": options.servers,
            "group.id": options.group,
            "enable.auto.commit": False,
            "auto.offset.reset": "earliest",
            "enable.partition.eof": True,
        },
        logger=logger,
    )
    producer = Producer(
        {
            "bootstrap.servers": options.servers,
            "enable.idempotence": True,
            "acks": "all",
            "delivery.timeout.ms": DELIVERY_SECONDS * 1000,
        },
        logger=logger,
    )
    try:
        router.partitions = _partitions(consumer, options.metrics_topic)
        consumer.assign(
            [
                TopicPartition(options.metrics_topic, p, router.offsets.get(p, OFFSET_BEGINNING))
                for p in sorted(router.partitions)
            ]
        )
        logger.info("Consumindo %s %s", options.metrics_topic, "do estado salvo" if resumed else "do início")
        _loop(router, consumer, producer, options, path, stopping)
    except KafkaException as exc:
        raise AnalyticsError(f"Falha no Kafka: {exc.args[0].str()}") from exc
    finally:
        consumer.close()


def _loop(router: Router, consumer, producer, options: Options, path: Path, stopping) -> None:
    at_end: set[int] = set()
    saved = reported = time.monotonic()
    dirty = False
    while True:
        if stopping.is_set():
            if dirty:
                _save(router, consumer, options, path)
            return
        for message in consumer.consume(2000, 0.5):
            error = message.error()
            if error is None:
                at_end.discard(message.partition())
                headers = dict(message.headers() or [])
                router.add(message.partition(), message.offset(), message.value(), headers)
                dirty = True
            elif error.code() == KafkaError._PARTITION_EOF:
                at_end.add(message.partition())
            elif error.fatal():
                raise KafkaException(error)
            else:
                logger.warning("Kafka: %s", error.str())  # o cliente se recupera sozinho
            if stopping.is_set():
                # Parar durante uma consulta a API pode ter pulado um evento: vale o estado anterior.
                return
        _send(producer, options.results_topic, router.advance(caught_up=at_end >= router.partitions))
        now = time.monotonic()
        if dirty and now - saved >= SAVE_SECONDS:
            _save(router, consumer, options, path)
            saved, dirty = now, False
        if now - reported >= REPORT_SECONDS:
            reported = now
            for run_id, run in router.runs.items():
                logger.info("Simulação %s: %s", run_id, _format(run.counts))


def _save(router: Router, consumer, options: Options, path: Path) -> None:
    router.save(path)
    # Quem manda e o offset do estado. Este so deixa o atraso visivel nas ferramentas do Kafka.
    offsets = [TopicPartition(options.metrics_topic, p, offset) for p, offset in router.offsets.items()]
    consumer.commit(offsets=offsets, asynchronous=True)


def _send(producer, topic: str, messages: list[tuple[str, dict]]) -> None:
    """Espera a confirmacao do broker: o estado so e gravado depois que os passos dele estao a salvo."""
    if not messages:
        return
    errors: list[KafkaError] = []

    def delivered(error, _message) -> None:
        if error is not None:
            errors.append(error)

    for key, content in messages:
        value = json.dumps(content, ensure_ascii=False).encode()
        while True:
            try:
                producer.produce(topic, value=value, key=key.encode(), on_delivery=delivered)
                break
            except BufferError:
                producer.poll(0.5)
        producer.poll(0)
    if producer.flush(DELIVERY_SECONDS + 5) or errors:
        raise AnalyticsError(f"Resultados não entregues ao Kafka: {errors[:1]}")


def _partitions(consumer, topic: str) -> set[int]:
    found = consumer.list_topics(topic, timeout=15).topics[topic]
    if found.error is not None:
        raise AnalyticsError(f"Tópico {topic}: {found.error.str()}")
    return set(found.partitions)


def _format(counts: dict[str, int]) -> str:
    return ", ".join(
        f"{name}={counts.get(name, 0)}" for name in ("accepted", "duplicated", "late", "ignored")
    )

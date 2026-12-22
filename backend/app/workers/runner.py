"""Laco comum dos consumidores do Kafka.

Garantia: pelo menos uma vez. O offset so e confirmado depois do commit no banco e da entrega dos recusados ao
DLQ. Se o processo cair entre os dois, as mensagens voltam, e a gravacao idempotente as reconhece.
"""

import json
import logging
import signal
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from confluent_kafka import Consumer, KafkaError, KafkaException, Message, Producer, TopicPartition
from prometheus_client import Counter, Gauge, Histogram, start_http_server
from sqlalchemy.exc import DBAPIError, OperationalError, SQLAlchemyError

from app.core.config import settings
from app.infrastructure.database.session import SessionLocal
from app.modules.workers.service import beat

logger = logging.getLogger(__name__)

POLL_SECONDS = 0.5
REPORT_SECONDS = 30
MAX_RETRY_SECONDS = 30
# Conflito com outra transacao, ou celula excluida no meio do lote: refazer resolve. Mais que isso, e defeito.
MAX_ATTEMPTS = 5
END_OF_STREAM = b"end-of-stream"
HEARTBEAT_SECONDS = 15
LAG_SECONDS = 10
LAG_TIMEOUT = 2

MESSAGES = Counter(
    "kafka_messages_consumed_total", "Mensagens gravadas, pelo resultado", ["worker", "outcome"]
)
BATCH_SECONDS = Histogram(
    "kafka_batch_duration_seconds",
    "Tempo de gravacao de um lote, com as novas tentativas",
    ["worker"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60),
)
LAG = Gauge(
    "kafka_consumer_lag", "Mensagens no topico ainda nao lidas pelo grupo", ["worker", "topic", "partition"]
)


@dataclass
class Outcome:
    """Resultado de um lote: contagens para o log e motivos de cada mensagem recusada."""

    counts: dict[str, int] = field(default_factory=dict)
    rejected: dict[int, list[dict]] = field(default_factory=dict)


Handler = Callable[[Sequence[Message]], Outcome]


class Worker:
    def __init__(self, name: str, topic: str, dlq_topic: str, handle: Handler) -> None:
        self.name, self.topic, self.dlq_topic, self.handle = name, topic, dlq_topic, handle
        self.stopping = threading.Event()
        self.totals: dict[str, int] = {}
        self.lag: dict[int, int] = {}
        self.started_at = datetime.now(UTC)
        self._dirty = False

    def run(self) -> None:
        """Roda ate stop() ou SIGTERM. O lote em andamento termina de ser gravado antes de sair."""
        consumer = Consumer(
            {
                "bootstrap.servers": settings.KAFKA_BOOTSTRAP_SERVERS,
                "group.id": f"{settings.KAFKA_GROUP_PREFIX}-{self.name}",
                "enable.auto.commit": False,
                "auto.offset.reset": "earliest",
                "partition.assignment.strategy": "cooperative-sticky",
            },
            logger=logger,
        )
        producer = Producer(
            {"bootstrap.servers": settings.KAFKA_BOOTSTRAP_SERVERS, "enable.idempotence": True}, logger=logger
        )
        consumer.subscribe([self.topic])
        logger.info("%s: consumindo %s", self.name, self.topic)
        reported = measured = beaten = float("-inf")
        try:
            while not self.stopping.is_set():
                messages = self._usable(consumer.consume(settings.KAFKA_BATCH_SIZE, POLL_SECONDS))
                if messages and not self._process(consumer, producer, messages):
                    break
                now = time.monotonic()
                if now - measured >= LAG_SECONDS:
                    measured = now
                    self._measure_lag(consumer)
                if now - beaten >= HEARTBEAT_SECONDS:
                    beaten = now
                    self._heartbeat()
                if now - reported >= REPORT_SECONDS:
                    reported = now
                    self._report()
        finally:
            consumer.close()
            self._dirty = True
            self._report()

    def stop(self, *_: object) -> None:
        self.stopping.set()

    def _usable(self, messages: list[Message]) -> list[Message]:
        usable = []
        for message in messages:
            error = message.error()
            if error is None:
                usable.append(message)
            elif error.fatal() or error.code() in (
                KafkaError.TOPIC_AUTHORIZATION_FAILED,
                KafkaError.GROUP_AUTHORIZATION_FAILED,
            ):
                raise KafkaException(error)
            else:
                logger.warning("%s: %s", self.name, error.str())  # o cliente se recupera sozinho
        return usable

    def _process(self, consumer: Consumer, producer: Producer, messages: list[Message]) -> bool:
        """False se foi preciso parar antes de gravar: sem commit, o lote sera entregue de novo."""
        started = time.perf_counter()
        outcome = self._handle(messages)
        if outcome is None:
            return False
        BATCH_SECONDS.labels(self.name).observe(time.perf_counter() - started)
        self._send_rejected(producer, messages, outcome.rejected)
        offsets: dict[tuple[str, int], int] = {}
        for message in messages:
            key = message.topic(), message.partition()
            offsets[key] = max(offsets.get(key, 0), message.offset() + 1)
        try:
            consumer.commit(
                offsets=[TopicPartition(*key, offset) for key, offset in offsets.items()], asynchronous=False
            )
        except KafkaException as exc:
            # Ja esta gravado. Quem receber estas mensagens de novo as reconhecera como repetidas.
            logger.warning("%s: offsets não confirmados (%s)", self.name, exc.args[0].str())
        for name, value in {**outcome.counts, "rejected": len(outcome.rejected)}.items():
            self.totals[name] = self.totals.get(name, 0) + value
            MESSAGES.labels(self.name, name).inc(value)
        self._dirty = True
        return True

    def _handle(self, messages: list[Message]) -> Outcome | None:
        attempt = 0
        while True:
            try:
                return self.handle(messages)
            except DBAPIError as exc:
                attempt += 1
                # Banco fora do ar: espera o tempo que for, porque descartar perderia dados.
                offline = isinstance(exc, OperationalError)
                if not offline and attempt >= MAX_ATTEMPTS:
                    raise
                wait = min(2**attempt / 2, MAX_RETRY_SECONDS)
                logger.warning("%s: falha no banco, nova tentativa em %.0f s: %s", self.name, wait, exc.orig)
                if self.stopping.wait(wait):
                    return None

    def _send_rejected(
        self, producer: Producer, messages: list[Message], rejected: dict[int, list[dict]]
    ) -> None:
        if not rejected:
            return
        errors: list[KafkaError] = []

        def delivered(error: KafkaError | None, _: Message) -> None:
            if error is not None:
                errors.append(error)

        for position, reasons in sorted(rejected.items()):
            message = messages[position]
            content = {
                "reasons": reasons,
                "topic": message.topic(),
                "partition": message.partition(),
                "offset": message.offset(),
                "value": (message.value() or b"").decode(errors="replace"),
            }
            value = json.dumps(content, ensure_ascii=False).encode()
            producer.produce(self.dlq_topic, value=value, key=message.key(), on_delivery=delivered)
            producer.poll(0)
        if producer.flush(60) or errors:
            # Sem o DLQ, confirmar o offset perderia o motivo: melhor cair e receber o lote de novo.
            raise RuntimeError(f"Mensagens recusadas não entregues a {self.dlq_topic}: {errors[:1]}")
        first = rejected[min(rejected)][0]
        logger.warning("%s: %d recusadas; a primeira: %s", self.name, len(rejected), first["message"])

    def _measure_lag(self, consumer: Consumer) -> None:
        """Atraso por particao: o fim do topico menos a posicao do grupo. Sem leitura ainda, a confirmada."""
        try:
            partitions = consumer.assignment()
            positions = consumer.position(partitions) if partitions else []
            unknown = [item for item in positions if item.offset < 0]
            committed = {
                item.partition: item.offset
                for item in (consumer.committed(unknown, timeout=LAG_TIMEOUT) if unknown else [])
            }
            lag = {}
            for item in positions:
                low, high = consumer.get_watermark_offsets(item, timeout=LAG_TIMEOUT, cached=False)
                offset = item.offset if item.offset >= 0 else committed.get(item.partition, -1)
                lag[item.partition] = max(high - (offset if offset >= 0 else low), 0)
        except KafkaException as exc:
            logger.warning("%s: atraso não medido (%s)", self.name, exc.args[0].str() if exc.args else exc)
            return
        LAG.clear()
        for partition, value in lag.items():
            LAG.labels(self.name, self.topic, str(partition)).set(value)
        self.lag = lag

    def _heartbeat(self) -> None:
        details = {"topic": self.topic, "totals": self.totals, "lag": sum(self.lag.values())}
        try:
            with SessionLocal() as session:
                beat(session, f"{self.name}-consumer", self.started_at, details)
        except SQLAlchemyError as exc:
            logger.warning("%s: sinal de vida não gravado: %s", self.name, exc)

    def _report(self) -> None:
        if self._dirty:
            self._dirty = False
            counts = ", ".join(f"{name}={value}" for name, value in self.totals.items())
            logger.info("%s: total desde o início: %s", self.name, counts or "nada recebido")


def header(message: Message, name: str) -> bytes | None:
    return dict(message.headers() or []).get(name)


def run_until_signal(worker: Worker) -> None:
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, worker.stop)
    if settings.WORKER_METRICS_PORT:
        start_http_server(settings.WORKER_METRICS_PORT)
        logger.info("%s: métricas em :%d/metrics", worker.name, settings.WORKER_METRICS_PORT)
    worker.run()

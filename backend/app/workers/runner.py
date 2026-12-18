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

from confluent_kafka import Consumer, KafkaError, KafkaException, Message, Producer, TopicPartition
from sqlalchemy.exc import DBAPIError, OperationalError

from app.core.config import settings

logger = logging.getLogger(__name__)

POLL_SECONDS = 0.5
REPORT_SECONDS = 30
MAX_RETRY_SECONDS = 30
# Conflito com outra transacao, ou celula excluida no meio do lote: refazer resolve. Mais que isso, e defeito.
MAX_ATTEMPTS = 5
END_OF_STREAM = b"end-of-stream"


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
        reported = time.monotonic()
        try:
            while not self.stopping.is_set():
                messages = self._usable(consumer.consume(settings.KAFKA_BATCH_SIZE, POLL_SECONDS))
                if messages and not self._process(consumer, producer, messages):
                    break
                if time.monotonic() - reported >= REPORT_SECONDS:
                    reported = time.monotonic()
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
        outcome = self._handle(messages)
        if outcome is None:
            return False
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
    worker.run()

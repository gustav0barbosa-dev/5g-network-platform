"""Envio de comandos pelo Kafka, a partir da API. Os consumidores ficam em app/workers."""

import json
import logging
import threading
import time
from collections.abc import Callable
from functools import lru_cache
from typing import Annotated, Any

from confluent_kafka import KafkaException, Producer
from confluent_kafka.admin import AdminClient
from fastapi import Depends

from app.core.config import settings
from app.core.errors import ServiceUnavailableError

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 5
# /health/ready pergunta ao broker no maximo uma vez nesse intervalo, e espera no maximo PROBE_SECONDS.
PROBE_CACHE_SECONDS = 10
PROBE_SECONDS = 2

CommandSender = Callable[[str, dict[str, Any]], None]


@lru_cache
def _producer() -> Producer:
    return Producer(
        {
            "bootstrap.servers": settings.KAFKA_BOOTSTRAP_SERVERS,
            "enable.idempotence": True,
            "delivery.timeout.ms": TIMEOUT_SECONDS * 1000,
        },
        logger=logger,
    )


def send_command(key: str, content: dict[str, Any]) -> None:
    """So volta depois de o broker confirmar. A chave mantem em ordem os comandos de uma sessao."""
    results = []
    producer = _producer()
    try:
        producer.produce(
            settings.KAFKA_COMMANDS_TOPIC,
            key=key.encode(),
            value=json.dumps(content, ensure_ascii=False).encode(),
            on_delivery=lambda error, _: results.append(error),
        )
        producer.flush(TIMEOUT_SECONDS + 1)
    except (KafkaException, BufferError) as exc:
        results.append(exc)
    if not results or results[0] is not None:
        logger.error("Comando não entregue ao Kafka: %s", results)
        raise ServiceUnavailableError("O Kafka não confirmou o comando. Tente de novo em instantes")


def get_command_sender() -> CommandSender:
    return send_command


CommandSenderDep = Annotated[CommandSender, Depends(get_command_sender)]


@lru_cache
def _admin() -> AdminClient:
    return AdminClient({"bootstrap.servers": settings.KAFKA_BOOTSTRAP_SERVERS}, logger=logger)


_probe_lock = threading.Lock()
_probe: tuple[float, bool] | None = None


def kafka_reachable() -> bool:
    """O broker responde a uma listagem de topicos. A resposta vale por PROBE_CACHE_SECONDS."""
    global _probe
    with _probe_lock:
        if _probe is None or time.monotonic() - _probe[0] >= PROBE_CACHE_SECONDS:
            try:
                _admin().list_topics(timeout=PROBE_SECONDS)
                reachable = True
            except KafkaException as exc:
                logger.warning("Kafka inacessível: %s", exc.args[0].str() if exc.args else exc)
                reachable = False
            _probe = time.monotonic(), reachable
        return _probe[1]


def get_kafka_probe() -> Callable[[], bool]:
    return kafka_reachable


KafkaProbeDep = Annotated[Callable[[], bool], Depends(get_kafka_probe)]

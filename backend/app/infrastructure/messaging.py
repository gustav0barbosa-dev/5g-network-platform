"""Envio de comandos pelo Kafka, a partir da API. Os consumidores ficam em app/workers."""

import json
import logging
from collections.abc import Callable
from functools import lru_cache
from typing import Annotated, Any

from confluent_kafka import KafkaException, Producer
from fastapi import Depends

from app.core.config import settings
from app.core.errors import ServiceUnavailableError

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 5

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

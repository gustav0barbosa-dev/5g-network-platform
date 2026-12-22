"""Grava no banco as medicoes de network-metrics. Uso: python -m app.workers.metrics_consumer"""

from collections.abc import Sequence

from confluent_kafka import Message

from app.core.config import settings
from app.core.logging import configure_logging
from app.infrastructure.database.session import SessionLocal
from app.modules.ingestions.streaming import ingest_messages
from app.workers.runner import END_OF_STREAM, Outcome, Worker, header, run_until_signal


def handle(messages: Sequence[Message]) -> Outcome:
    # A marca de fim interessa ao detector; nao e uma medicao.
    positions = [i for i, message in enumerate(messages) if header(message, "type") != END_OF_STREAM]
    if not positions:
        return Outcome()
    with SessionLocal() as session:
        batch = ingest_messages(session, [messages[i].value() for i in positions])
    return Outcome(
        {"accepted": batch.accepted, "duplicated": batch.duplicated},
        {positions[i]: reasons for i, reasons in batch.rejected.items()},
    )


def main() -> None:
    configure_logging(settings.LOG_LEVEL, settings.LOG_FORMAT)
    run_until_signal(
        Worker("metrics", settings.KAFKA_METRICS_TOPIC, settings.KAFKA_METRICS_DLQ_TOPIC, handle)
    )


if __name__ == "__main__":
    main()

"""Registra os resultados da deteccao continua. Uso: python -m app.workers.analysis_consumer"""

from collections import Counter
from collections.abc import Sequence

from confluent_kafka import Message
from pydantic import ValidationError

from app.core.config import settings
from app.core.errors import DomainError
from app.core.logging import configure_logging
from app.infrastructure.database.session import SessionLocal
from app.modules.analyses.schemas import AnalysisResult
from app.modules.analyses.streaming import register_result
from app.modules.ingestions.streaming import validation_reasons
from app.workers.runner import Outcome, Worker, run_until_signal


def handle(messages: Sequence[Message]) -> Outcome:
    """Uma transacao por mensagem, na ordem de chegada: as regras de incidente dependem dela."""
    counts, rejected = Counter(), {}
    with SessionLocal() as session:
        for position, message in enumerate(messages):
            try:
                result = AnalysisResult.model_validate_json(message.value() or b"")
                changed = register_result(session, result)
                counts["registered" if changed else "duplicated"] += 1
            except ValidationError as exc:
                rejected[position] = validation_reasons(exc)
            except DomainError as exc:
                rejected[position] = [{"code": exc.code, "field": None, "message": exc.message}]
    return Outcome(dict(counts), rejected)


def main() -> None:
    configure_logging(settings.LOG_LEVEL, settings.LOG_FORMAT)
    run_until_signal(
        Worker("analyses", settings.KAFKA_ANALYSIS_TOPIC, settings.KAFKA_ANALYSIS_DLQ_TOPIC, handle)
    )


if __name__ == "__main__":
    main()

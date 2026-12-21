"""Gravacao das medicoes recebidas por streaming, com o contrato e a insercao do envio em lote."""

from collections.abc import Sequence
from dataclasses import dataclass, field

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.modules.ingestions.service import insert_metrics, resolve_references
from app.modules.metrics.contracts import NetworkMetricEvent

Reason = dict[str, str | None]


@dataclass(frozen=True)
class StreamBatch:
    accepted: int = 0
    duplicated: int = 0
    rejected: dict[int, list[Reason]] = field(default_factory=dict)  # posicao da mensagem: motivos


def ingest_messages(session: Session, values: Sequence[bytes | None]) -> StreamBatch:
    """Grava em uma transacao o que for valido. Quem chama so confirma os offsets depois do retorno."""
    events, rejected = [], {}
    for position, value in enumerate(values):
        try:
            events.append((position, NetworkMetricEvent.model_validate_json(value or b"")))
        except ValidationError as exc:
            rejected[position] = validation_reasons(exc)
    try:
        metrics, unknown = resolve_references(session, events)
        accepted = insert_metrics(session, metrics)
        session.commit()
    except Exception:
        session.rollback()
        raise
    for position, code, name, message in unknown:
        rejected.setdefault(position, []).append({"code": code, "field": name, "message": message})
    return StreamBatch(accepted, len(metrics) - accepted, rejected)


def validation_reasons(exc: ValidationError) -> list[Reason]:
    return [
        {
            "code": "validation_error",
            "field": ".".join(str(part) for part in error["loc"]) or None,
            "message": error["msg"],
        }
        for error in exc.errors(include_url=False, include_context=False, include_input=False)
    ]

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base, EntityMixin, string_enum
from app.modules.analyses.models import Classification, Severity


class IncidentStatus(StrEnum):
    OPEN = "OPEN"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    RESOLVED = "RESOLVED"
    DISMISSED = "DISMISSED"


TRANSITIONS = {
    IncidentStatus.OPEN: {IncidentStatus.ACKNOWLEDGED, IncidentStatus.RESOLVED, IncidentStatus.DISMISSED},
    IncidentStatus.ACKNOWLEDGED: {IncidentStatus.RESOLVED, IncidentStatus.DISMISSED},
    IncidentStatus.RESOLVED: set(),
    IncidentStatus.DISMISSED: set(),
}
FINAL_STATUSES = {IncidentStatus.RESOLVED, IncidentStatus.DISMISSED}


class IncidentEventType(StrEnum):
    OPENED = "opened"
    ANOMALY_ADDED = "anomaly_added"
    RECLASSIFIED = "reclassified"
    RISK_INCREASED = "risk_increased"
    ANOMALY_ENDED = "anomaly_ended"
    STATUS_CHANGED = "status_changed"


class Actor(StrEnum):
    SYSTEM = "system"
    OPERATOR = "operator"


class Incident(EntityMixin, Base):
    __tablename__ = "incidents"
    __table_args__ = (
        CheckConstraint("risk_score >= 0 AND risk_score <= 100", name="risk_score_range"),
        CheckConstraint("closed_at IS NULL OR closed_at >= opened_at", name="period"),
        CheckConstraint("classification <> 'normal_variation'", name="real_classification"),
        CheckConstraint(
            "(status IN ('RESOLVED', 'DISMISSED')) = (closed_at IS NOT NULL)", name="closed_when_final"
        ),
        Index(None, "analysis_run_id", "risk_score", "opened_at"),
        Index(None, "analysis_run_id", "status"),
        Index(None, "updated_at"),
    )

    analysis_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"))
    cell_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cells.id", ondelete="RESTRICT"), index=True)
    classification: Mapped[Classification] = mapped_column(string_enum(Classification, "classification"))
    status: Mapped[IncidentStatus] = mapped_column(string_enum(IncidentStatus, "status"))
    severity: Mapped[Severity] = mapped_column(string_enum(Severity, "severity"))
    risk_score: Mapped[float]
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IncidentAnomaly(Base):
    """Cada anomalia pertence a no maximo um incidente."""

    __tablename__ = "incident_anomalies"

    incident_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), primary_key=True
    )
    anomaly_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("anomalies.id", ondelete="CASCADE"), primary_key=True, unique=True
    )


class IncidentEvent(EntityMixin, Base):
    """Historico. occurred_at e o tempo dos dados para o sistema e o tempo real para o operador."""

    __tablename__ = "incident_events"
    __table_args__ = (
        UniqueConstraint("incident_id", "sequence"),
        CheckConstraint("sequence >= 1", name="sequence"),
    )

    incident_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"))
    sequence: Mapped[int]
    event_type: Mapped[IncidentEventType] = mapped_column(string_enum(IncidentEventType, "event_type"))
    from_status: Mapped[IncidentStatus | None] = mapped_column(string_enum(IncidentStatus, "from_status"))
    to_status: Mapped[IncidentStatus | None] = mapped_column(string_enum(IncidentStatus, "to_status"))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor: Mapped[Actor] = mapped_column(string_enum(Actor, "actor"))
    note: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB)

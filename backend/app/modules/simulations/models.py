import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base, EntityMixin, string_enum


class SimulationEventType(StrEnum):
    CONGESTION = "congestion"
    INTERFERENCE = "interference"
    OUTAGE = "outage"
    BACKHAUL_DEGRADATION = "backhaul_degradation"


class SimulationRun(EntityMixin, Base):
    """started_at e finished_at delimitam o periodo simulado, e nao a hora em que o simulador rodou."""

    __tablename__ = "simulation_runs"

    scenario: Mapped[str] = mapped_column(String(100))
    parameters: Mapped[dict[str, Any]] = mapped_column(JSONB)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SimulationEvent(EntityMixin, Base):
    """Gabarito: uma degradacao injetada em uma celula durante [started_at, ended_at)."""

    __tablename__ = "simulation_events"
    __table_args__ = (
        CheckConstraint("severity > 0 AND severity <= 1", name="severity_range"),
        CheckConstraint("ended_at > started_at", name="period"),
        Index(None, "simulation_run_id", "cell_id", "started_at"),
    )

    simulation_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("simulation_runs.id", ondelete="CASCADE"))
    cell_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cells.id", ondelete="RESTRICT"))
    event_type: Mapped[SimulationEventType] = mapped_column(string_enum(SimulationEventType, "event_type"))
    severity: Mapped[float]
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base, EntityMixin, string_enum


class SessionStatus(StrEnum):
    REQUESTED = "REQUESTED"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


ACTIVE_STATUSES = (SessionStatus.REQUESTED, SessionStatus.RUNNING, SessionStatus.STOPPING)


class SimulationSession(EntityMixin, Base):
    """Uma transmissao ao vivo pedida pela interface. O simulador a executa e informa o andamento.

    updated_at muda a cada aviso do simulador; sem avisos, a sessao e dada como perdida.
    """

    __tablename__ = "simulation_sessions"
    __table_args__ = (
        CheckConstraint("speed > 0", name="speed_positive"),
        CheckConstraint("hours > 0", name="hours_positive"),
        # O detector e um so, e o simulador tambem: uma transmissao por vez, garantida pelo banco.
        Index(
            "uq_simulation_sessions_one_active",
            text("(true)"),
            unique=True,
            postgresql_where=text("status IN ('REQUESTED', 'RUNNING', 'STOPPING')"),
        ),
    )

    name: Mapped[str] = mapped_column(String(80))
    speed: Mapped[float]
    hours: Mapped[float]
    status: Mapped[SessionStatus] = mapped_column(string_enum(SessionStatus, "status"))
    requested_by: Mapped[str] = mapped_column(String(50))
    simulation_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("simulation_runs.id", ondelete="SET NULL"), index=True
    )
    cell_codes: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    data_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent: Mapped[int] = mapped_column(default=0, server_default="0")
    message: Mapped[str | None] = mapped_column(Text)

"""Ultimo sinal de vida de cada processo de fundo: consumidores, detector e monitor."""

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base


class WorkerHeartbeat(Base):
    """Uma linha por nome de processo; cada sinal substitui o anterior. A hora e a do banco."""

    __tablename__ = "worker_heartbeats"
    __table_args__ = (CheckConstraint("name ~ '^[a-z][a-z0-9-]*$'", name="name"),)

    name: Mapped[str] = mapped_column(String(50), primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    beat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))

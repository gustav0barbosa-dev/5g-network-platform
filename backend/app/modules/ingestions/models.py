import uuid
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base, EntityMixin


class IngestionBatch(EntityMixin, Base):
    __tablename__ = "ingestion_batches"
    __table_args__ = (CheckConstraint("total_rows = accepted + duplicated + rejected", name="totals"),)

    filename: Mapped[str] = mapped_column(String(255))
    file_sha256: Mapped[str] = mapped_column(String(64))
    total_rows: Mapped[int]
    accepted: Mapped[int]
    duplicated: Mapped[int]
    rejected: Mapped[int]


class IngestionRejection(EntityMixin, Base):
    """Um motivo de rejeicao; uma linha do arquivo pode ter varios."""

    __tablename__ = "ingestion_rejections"
    __table_args__ = (Index(None, "batch_id", "row_number"),)

    batch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ingestion_batches.id", ondelete="CASCADE"))
    row_number: Mapped[int]
    code: Mapped[str] = mapped_column(String(50))
    field: Mapped[str | None] = mapped_column(String(100))
    message: Mapped[str] = mapped_column(Text)
    raw_data: Mapped[dict[str, Any]] = mapped_column(JSONB)

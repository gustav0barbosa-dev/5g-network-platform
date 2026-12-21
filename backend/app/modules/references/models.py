import uuid
from typing import Any

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base, EntityMixin


class SeasonalReference(EntityMixin, Base):
    """Valor esperado de cada indicador por hora local, como o modelo o aprendeu. O analytics o publica."""

    __tablename__ = "seasonal_references"
    __table_args__ = (UniqueConstraint("model_version_id", "cell_id"),)

    model_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_versions.id", ondelete="CASCADE"))
    cell_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cells.id", ondelete="CASCADE"), index=True)
    timezone: Mapped[str] = mapped_column(String(50))
    # {indicador: 48 valores}: horas 0 a 23 dos dias uteis e, depois, do fim de semana.
    median: Mapped[dict[str, Any]] = mapped_column(JSONB)
    scale: Mapped[dict[str, Any]] = mapped_column(JSONB)

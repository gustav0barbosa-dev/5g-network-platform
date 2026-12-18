from sqlalchemy import String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base, EntityMixin


class Region(EntityMixin, Base):
    __tablename__ = "regions"
    __table_args__ = (UniqueConstraint("name", "state"),)

    name: Mapped[str] = mapped_column(String(100))
    state: Mapped[str] = mapped_column(String(2))

import uuid
from enum import StrEnum

from sqlalchemy import CheckConstraint, Enum, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.infrastructure.database.base import Base, EntityMixin
from app.modules.regions.models import Region


class CellStatus(StrEnum):
    ONLINE = "ONLINE"
    ATTENTION = "ATTENTION"
    CRITICAL = "CRITICAL"
    OFFLINE = "OFFLINE"


class Technology(StrEnum):
    FOUR_G = "4G"
    FIVE_G = "5G"


def _enum(enum_cls: type[StrEnum], name: str) -> Enum:
    # VARCHAR + CHECK em vez de ENUM nativo: adicionar um valor vira uma migracao simples.
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=20,
        values_callable=lambda cls: [member.value for member in cls],
    )


class Cell(EntityMixin, Base):
    __tablename__ = "cells"
    __table_args__ = (
        CheckConstraint("latitude BETWEEN -90 AND 90", name="latitude_range"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="longitude_range"),
        CheckConstraint("max_capacity >= 0", name="max_capacity_positive"),
    )

    cell_code: Mapped[str] = mapped_column(String(50), unique=True)
    region_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("regions.id", ondelete="RESTRICT"), index=True)
    technology: Mapped[Technology] = mapped_column(_enum(Technology, "technology"))
    band: Mapped[str | None] = mapped_column(String(10))
    status: Mapped[CellStatus] = mapped_column(_enum(CellStatus, "status"), index=True)
    latitude: Mapped[float]
    longitude: Mapped[float]
    max_capacity: Mapped[int | None]

    region: Mapped[Region] = relationship(lazy="joined", innerjoin=True)

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.modules.regions.models import Region
from app.modules.regions.schemas import RegionCreate


def list_regions(session: Session) -> Sequence[Region]:
    return session.scalars(select(Region).order_by(Region.state, Region.name)).all()


def get_region(session: Session, region_id: uuid.UUID) -> Region:
    region = session.get(Region, region_id)
    if region is None:
        raise NotFoundError(f"Região não encontrada: {region_id}")
    return region


def create_region(session: Session, data: RegionCreate) -> Region:
    region = Region(**data.model_dump())
    session.add(region)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise ConflictError(f"Região {data.name}/{data.state} já existe") from exc
    return region

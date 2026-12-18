import uuid

from fastapi import APIRouter, status

from app.infrastructure.database.session import SessionDep
from app.modules.regions import service
from app.modules.regions.schemas import RegionCreate, RegionRead

router = APIRouter(prefix="/regions", tags=["Regiões"])


@router.get("", response_model=list[RegionRead], summary="Listar regiões")
def list_regions(session: SessionDep):
    return service.list_regions(session)


@router.get("/{region_id}", response_model=RegionRead, summary="Buscar região")
def get_region(region_id: uuid.UUID, session: SessionDep):
    return service.get_region(session, region_id)


@router.post("", response_model=RegionRead, status_code=status.HTTP_201_CREATED, summary="Criar região")
def create_region(data: RegionCreate, session: SessionDep):
    return service.create_region(session, data)

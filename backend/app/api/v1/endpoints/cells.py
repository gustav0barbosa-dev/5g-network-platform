import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.infrastructure.database.session import SessionDep
from app.modules.cells import service
from app.modules.cells.models import CellStatus
from app.modules.cells.schemas import CellRead, CellStats, CellStatusUpdate, CellWrite

router = APIRouter(prefix="/cells", tags=["Células"])


@router.get("", response_model=list[CellRead], summary="Listar células, com filtros")
def list_cells(
    session: SessionDep,
    region_id: uuid.UUID | None = None,
    status: CellStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
):
    return service.list_cells(session, region_id=region_id, status=status, limit=limit, offset=offset)


@router.get("/stats", response_model=CellStats, summary="Total de células por status")
def get_stats(session: SessionDep):
    return service.get_stats(session)


@router.get("/by-code/{cell_code}", response_model=CellRead, summary="Buscar célula pelo código")
def get_cell_by_code(cell_code: str, session: SessionDep):
    return service.get_cell_by_code(session, cell_code)


@router.get("/{cell_id}", response_model=CellRead, summary="Buscar célula pelo ID")
def get_cell(cell_id: uuid.UUID, session: SessionDep):
    return service.get_cell(session, cell_id)


@router.post("", response_model=CellRead, status_code=status.HTTP_201_CREATED, summary="Criar célula")
def create_cell(data: CellWrite, session: SessionDep):
    return service.create_cell(session, data)


@router.put("/{cell_id}", response_model=CellRead, summary="Substituir os dados da célula")
def replace_cell(cell_id: uuid.UUID, data: CellWrite, session: SessionDep):
    return service.replace_cell(session, cell_id, data)


@router.patch("/{cell_id}/status", response_model=CellRead, summary="Atualizar o status da célula")
def update_status(cell_id: uuid.UUID, data: CellStatusUpdate, session: SessionDep):
    return service.update_status(session, cell_id, data.status)


@router.delete("/{cell_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Excluir célula")
def delete_cell(cell_id: uuid.UUID, session: SessionDep):
    service.delete_cell(session, cell_id)

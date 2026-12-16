import uuid
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import AwareDatetime

from app.infrastructure.database.session import SessionDep
from app.modules.metrics import service
from app.modules.metrics.schemas import MetricRead

router = APIRouter(prefix="/metrics", tags=["Métricas"])


@router.get("", response_model=list[MetricRead], summary="Consultar métricas de uma célula por período")
def list_metrics(
    session: SessionDep,
    cell_id: uuid.UUID,
    start: Annotated[AwareDatetime | None, Query(description="Início, inclusivo; fuso obrigatório")] = None,
    end: Annotated[AwareDatetime | None, Query(description="Fim, exclusivo; fuso obrigatório")] = None,
    simulation_run_id: Annotated[
        uuid.UUID | None,
        Query(description="Somente esta simulação; sem ele, vêm medições de todas as origens"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
):
    return service.list_metrics(
        session,
        cell_id,
        start=start,
        end=end,
        simulation_run_id=simulation_run_id,
        limit=limit,
        offset=offset,
    )

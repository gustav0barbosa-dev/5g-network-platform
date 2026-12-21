import uuid
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import AwareDatetime

from app.infrastructure.database.session import SessionDep
from app.modules.metrics import service
from app.modules.metrics.schemas import MetricRead
from app.modules.metrics.series import Bucket, MetricSeries, get_series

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


@router.get(
    "/series", response_model=MetricSeries, summary="Série agregada de uma célula, com a faixa esperada"
)
def get_metric_series(
    session: SessionDep,
    cell_id: uuid.UUID,
    start: Annotated[AwareDatetime | None, Query(description="Sem ele, `hours` antes do fim")] = None,
    end: Annotated[AwareDatetime | None, Query(description="Exclusivo; sem ele, a última medição")] = None,
    hours: Annotated[int, Query(ge=1, le=8784)] = 24,
    bucket: Annotated[Bucket, Query(description="Dias em UTC")] = Bucket.FIVE_MINUTES,
    simulation_run_id: uuid.UUID | None = None,
    analysis_run_id: Annotated[
        uuid.UUID | None, Query(description="Define a simulação e o modelo da faixa esperada")
    ] = None,
):
    return get_series(
        session,
        cell_id,
        bucket=bucket,
        start=start,
        end=end,
        hours=hours,
        simulation_run_id=simulation_run_id,
        analysis_run_id=analysis_run_id,
    )

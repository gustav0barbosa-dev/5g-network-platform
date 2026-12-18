import uuid
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import AwareDatetime

from app.infrastructure.database.session import SessionDep
from app.modules.analyses import service
from app.modules.analyses.models import Classification
from app.modules.analyses.schemas import AnomalyDetail, AnomalyRead

router = APIRouter(prefix="/anomalies", tags=["Anomalias"])


@router.get(
    "", response_model=list[AnomalyRead], summary="Listar anomalias de uma análise, em ordem de início"
)
def list_anomalies(
    session: SessionDep,
    analysis_run_id: uuid.UUID,
    cell_id: uuid.UUID | None = None,
    classification: Annotated[
        Classification | None, Query(description="Classe da avaliação mais recente")
    ] = None,
    start: Annotated[
        AwareDatetime | None, Query(description="Anomalias que terminam depois; fuso obrigatório")
    ] = None,
    end: Annotated[
        AwareDatetime | None, Query(description="Anomalias que começam antes; fuso obrigatório")
    ] = None,
    min_score: Annotated[
        float | None, Query(ge=0, le=100, description="Score da avaliação mais recente")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
):
    return service.list_anomalies(
        session,
        analysis_run_id,
        cell_id=cell_id,
        classification=classification,
        start=start,
        end=end,
        min_score=min_score,
        limit=limit,
        offset=offset,
    )


@router.get("/{anomaly_id}", response_model=AnomalyDetail, summary="Anomalia com avaliações e explicações")
def get_anomaly(anomaly_id: uuid.UUID, session: SessionDep):
    return service.get_anomaly(session, anomaly_id)

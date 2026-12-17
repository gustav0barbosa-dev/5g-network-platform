import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.infrastructure.database.session import SessionDep
from app.modules.analyses import service
from app.modules.analyses.schemas import AnalysisCreate, AnalysisRead

router = APIRouter(prefix="/analyses", tags=["Análises"])


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses={200: {"description": "Já registrada, com o mesmo conteúdo"}},
    summary="Registrar análise: anomalias, risco, explicações e incidentes",
)
def register_analysis(data: AnalysisCreate, session: SessionDep, response: Response) -> dict:
    """Recebe o analysis.json de `network_analytics analyze`. Reenviar o mesmo conteúdo não altera nada."""
    run, created = service.register_analysis(session, data)
    if not created:
        response.status_code = status.HTTP_200_OK
    return {"id": run.id}


@router.get(
    "", response_model=list[AnalysisRead], summary="Listar análises, mais recentes primeiro, com totais"
)
def list_analyses(
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
):
    return service.list_analyses(session, limit=limit, offset=offset)


@router.get(
    "/{analysis_id}", response_model=AnalysisRead, summary="Análise com totais por classe e severidade"
)
def get_analysis(analysis_id: uuid.UUID, session: SessionDep):
    return service.get_analysis(session, analysis_id)

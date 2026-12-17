from fastapi import APIRouter, Response, status

from app.infrastructure.database.session import SessionDep
from app.modules.analyses import service
from app.modules.analyses.schemas import AnalysisCreate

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

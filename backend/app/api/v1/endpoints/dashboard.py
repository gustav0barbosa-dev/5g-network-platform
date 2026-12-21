import uuid

from fastapi import APIRouter

from app.infrastructure.database.session import SessionDep
from app.modules.dashboard import service
from app.modules.dashboard.schemas import Overview, RiskSummary

router = APIRouter(tags=["Painel"])


@router.get(
    "/overview", response_model=Overview, summary="Células por status, incidentes ativos e risco por região"
)
def get_overview(session: SessionDep, analysis_run_id: uuid.UUID | None = None):
    return service.get_overview(session, analysis_run_id)


@router.get("/risk-summary", response_model=RiskSummary, summary="Distribuição, composição e maiores riscos")
def get_risk_summary(analysis_run_id: uuid.UUID, session: SessionDep):
    return service.get_risk_summary(session, analysis_run_id)

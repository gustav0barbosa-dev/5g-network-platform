import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.infrastructure.database.session import SessionDep
from app.modules.model_monitoring import service
from app.modules.model_monitoring.models import EvaluationScope
from app.modules.model_monitoring.schemas import (
    DriftReportRead,
    DriftReportsReplace,
    EvaluationRead,
    EvaluationsReplace,
    InferenceStatCreate,
    ModelPerformance,
)

router = APIRouter(tags=["Modelos"])
Limit = Annotated[int, Query(ge=1, le=500)]
Offset = Annotated[int, Query(ge=0, le=1_000_000)]


@router.put(
    "/model-evaluations",
    response_model=list[EvaluationRead],
    summary="Substituir a avaliação de uma análise contra o gabarito (network_analytics monitor)",
)
def replace_evaluations(data: EvaluationsReplace, session: SessionDep):
    return service.replace_evaluations(session, data)


@router.get(
    "/model-evaluations",
    response_model=list[EvaluationRead],
    summary="Avaliações por análise e escopo, mais recentes primeiro",
)
def list_evaluations(
    session: SessionDep,
    model_version_id: uuid.UUID | None = None,
    analysis_run_id: uuid.UUID | None = None,
    scope: EvaluationScope | None = None,
    limit: Limit = 100,
    offset: Offset = 0,
):
    return service.list_evaluations(
        session,
        model_version_id=model_version_id,
        analysis_run_id=analysis_run_id,
        scope=scope,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/inference-stats",
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"description": "Janela já gravada, igual"},
        409: {"description": "Mesmo id, outro conteúdo"},
    },
    summary="Registrar a latência de inferência de uma janela do detector contínuo",
)
def record_inference(data: InferenceStatCreate, session: SessionDep, response: Response) -> dict:
    if not service.record_inference(session, data):
        response.status_code = status.HTTP_200_OK
    return {"id": data.id}


@router.get(
    "/model-versions/{model_id}/performance",
    response_model=ModelPerformance,
    summary="Desempenho da versão: avaliação por escopo, latência e o drift mais recente",
)
def performance(model_id: uuid.UUID, session: SessionDep):
    return service.performance(session, model_id)


@router.put(
    "/drift-reports",
    response_model=list[DriftReportRead],
    summary="Substituir o relatório de drift de uma análise (network_analytics monitor)",
)
def replace_drift_reports(data: DriftReportsReplace, session: SessionDep):
    return service.replace_drift_reports(session, data)


@router.get(
    "/drift-reports",
    response_model=list[DriftReportRead],
    summary="Relatórios de drift, mais recentes primeiro",
)
def list_drift_reports(
    session: SessionDep,
    model_version_id: uuid.UUID | None = None,
    analysis_run_id: uuid.UUID | None = None,
    alert: bool | None = None,
    limit: Limit = 100,
    offset: Offset = 0,
):
    return service.list_drift_reports(
        session,
        model_version_id=model_version_id,
        analysis_run_id=analysis_run_id,
        alert=alert,
        limit=limit,
        offset=offset,
    )

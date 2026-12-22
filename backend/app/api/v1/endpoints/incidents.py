import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.security import CurrentUser
from app.infrastructure.database.session import SessionDep
from app.modules.analyses.models import Severity
from app.modules.incidents import service
from app.modules.incidents.models import IncidentStatus
from app.modules.incidents.schemas import IncidentDetail, IncidentRead, IncidentStatusUpdate

router = APIRouter(prefix="/incidents", tags=["Incidentes"])


@router.get(
    "", response_model=list[IncidentRead], summary="Listar incidentes de uma análise, maior risco primeiro"
)
def list_incidents(
    session: SessionDep,
    analysis_run_id: uuid.UUID,
    status: IncidentStatus | None = None,
    severity: Severity | None = None,
    cell_id: uuid.UUID | None = None,
    region_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
):
    return service.list_incidents(
        session,
        analysis_run_id,
        status=status,
        severity=severity,
        cell_id=cell_id,
        region_id=region_id,
        limit=limit,
        offset=offset,
    )


@router.get("/{incident_id}", response_model=IncidentDetail, summary="Incidente com anomalias e histórico")
def get_incident(incident_id: uuid.UUID, session: SessionDep):
    return service.get_incident(session, incident_id)


@router.patch(
    "/{incident_id}/status",
    response_model=IncidentDetail,
    responses={
        409: {"description": "Transição inválida, inclusive quando outro operador mudou o status antes"}
    },
    summary="Mudar o status: OPEN → ACKNOWLEDGED → RESOLVED; OPEN ou ACKNOWLEDGED → DISMISSED",
)
def update_status(incident_id: uuid.UUID, data: IncidentStatusUpdate, session: SessionDep, user: CurrentUser):
    return service.update_status(session, incident_id, data, user.username)

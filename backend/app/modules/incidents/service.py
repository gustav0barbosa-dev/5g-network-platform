import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.modules.analyses.models import Anomaly, Severity
from app.modules.analyses.schemas import AnomalyRead
from app.modules.analyses.service import anomaly_query, get_analysis_run
from app.modules.cells.models import Cell
from app.modules.incidents.models import (
    FINAL_STATUSES,
    TRANSITIONS,
    Actor,
    Incident,
    IncidentAnomaly,
    IncidentEvent,
    IncidentEventType,
    IncidentStatus,
)
from app.modules.incidents.schemas import (
    IncidentDetail,
    IncidentEventRead,
    IncidentRead,
    IncidentStatusUpdate,
)


def _incident_query():
    return select(Incident, Cell.cell_code, Cell.region_id).join(Cell, Cell.id == Incident.cell_id)


def _read(row) -> IncidentRead:
    incident, cell_code, region_id = row
    data = {
        column: getattr(incident, column) for column in IncidentRead.model_fields if hasattr(incident, column)
    }
    return IncidentRead(**data | {"cell_code": cell_code, "region_id": region_id})


def list_incidents(
    session: Session,
    analysis_run_id: uuid.UUID,
    *,
    status: IncidentStatus | None = None,
    severity: Severity | None = None,
    cell_id: uuid.UUID | None = None,
    region_id: uuid.UUID | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[IncidentRead]:
    """Maior risco primeiro."""
    get_analysis_run(session, analysis_run_id)
    query = _incident_query().where(Incident.analysis_run_id == analysis_run_id)
    if status is not None:
        query = query.where(Incident.status == status)
    if severity is not None:
        query = query.where(Incident.severity == severity)
    if cell_id is not None:
        query = query.where(Incident.cell_id == cell_id)
    if region_id is not None:
        query = query.where(Cell.region_id == region_id)
    query = query.order_by(Incident.risk_score.desc(), Incident.opened_at, Incident.id)
    return [_read(row) for row in session.execute(query.limit(limit).offset(offset)).all()]


def get_incident(session: Session, incident_id: uuid.UUID) -> IncidentDetail:
    """Tres consultas: o incidente, as anomalias e o historico."""
    row = session.execute(_incident_query().where(Incident.id == incident_id)).one_or_none()
    if row is None:
        raise NotFoundError(f"Incidente não encontrado: {incident_id}")
    query, _ = anomaly_query()
    anomalies = session.execute(
        query.where(IncidentAnomaly.incident_id == incident_id).order_by(Anomaly.started_at, Anomaly.id)
    ).all()
    events = session.scalars(
        select(IncidentEvent).where(IncidentEvent.incident_id == incident_id).order_by(IncidentEvent.sequence)
    ).all()
    return IncidentDetail(
        **_read(row).model_dump(),
        anomalies=[AnomalyRead.model_validate(item, from_attributes=True) for item in anomalies],
        events=[IncidentEventRead.model_validate(event) for event in events],
    )


def update_status(
    session: Session, incident_id: uuid.UUID, data: IncidentStatusUpdate, username: str
) -> IncidentDetail:
    """Decisao do operador. A linha fica bloqueada ate o commit: de dois pedidos simultaneos, um vence."""
    incident = session.scalar(select(Incident).where(Incident.id == incident_id).with_for_update())
    if incident is None:
        session.rollback()
        raise NotFoundError(f"Incidente não encontrado: {incident_id}")
    previous = incident.status
    if data.status not in TRANSITIONS[previous]:
        session.rollback()
        raise ConflictError(f"Transição inválida: {previous} para {data.status}")
    now = session.scalar(select(func.now()))
    incident.status = data.status
    if data.status in FINAL_STATUSES:
        incident.closed_at = max(now, incident.opened_at)
    sequence = session.scalar(
        select(func.coalesce(func.max(IncidentEvent.sequence), 0)).where(
            IncidentEvent.incident_id == incident_id
        )
    )
    session.add(
        IncidentEvent(
            incident_id=incident_id,
            sequence=sequence + 1,
            event_type=IncidentEventType.STATUS_CHANGED,
            from_status=previous,
            to_status=data.status,
            occurred_at=now,
            actor=Actor.OPERATOR,
            note=data.note,
            details={"user": username},
        )
    )
    session.commit()
    return get_incident(session, incident_id)

"""Registro da analise continua, um passo por vez, com as mesmas linhas e regras da analise em lote.

Cada passo e uma transacao. Receber o mesmo passo de novo nao altera nada; receber outro conteudo para algo ja
registrado e conflito.
"""

import uuid
from collections import defaultdict
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.errors import ConflictError
from app.modules.analyses.models import (
    AnalysisMode,
    AnalysisRun,
    AnalysisStatus,
    Anomaly,
    Explanation,
    RiskAssessment,
)
from app.modules.analyses.schemas import AnalysisCreate, AnalysisResult, AnomalyCreate
from app.modules.analyses.service import (
    anomaly_row,
    anomaly_spec,
    assessment_row,
    ensure_model_version,
    explanation_row,
    find_references,
    insert_incidents,
    insert_members_and_events,
    insert_rows,
)
from app.modules.incidents.models import Incident, IncidentAnomaly, IncidentEvent
from app.modules.incidents.rules import AssessmentSpec, CellTimeline, PlannedIncident

MUTABLE = ("classification", "status", "severity", "risk_score", "closed_at")


def register_result(session: Session, result: AnalysisResult) -> bool:
    """False quando nada mudou, porque o passo ja estava registrado."""
    data = result.analysis
    try:
        cell_ids = find_references(session, data)
        run = _lock_run(session, data)
        if result.type == "completed":
            changed = run.status != AnalysisStatus.COMPLETED
            run.status = AnalysisStatus.COMPLETED
        else:
            (anomaly,) = data.anomalies
            changed = _register_anomaly(session, data.id, cell_ids[anomaly.cell_code], anomaly)
        session.commit()
    except Exception:
        session.rollback()
        raise
    return changed


def _lock_run(session: Session, data: AnalysisCreate) -> AnalysisRun:
    """Cria a analise no primeiro passo. A linha fica bloqueada: os passos de uma analise nunca se cruzam."""
    header = {
        "model_version_id": ensure_model_version(session, data),
        "mode": AnalysisMode.STREAM,
        **data.model_dump(include={"simulation_run_id", "risk_policy_version", "started_at", "ended_at"}),
    }
    session.execute(
        pg_insert(AnalysisRun.__table__)
        .values(id=data.id, status=AnalysisStatus.RUNNING, **header)
        .on_conflict_do_nothing(index_elements=["id"])
    )
    run = session.scalar(
        select(AnalysisRun)
        .where(AnalysisRun.id == data.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    _same(run, header, f"Análise {data.id}")
    return run


def _register_anomaly(
    session: Session, analysis_id: uuid.UUID, cell_id: uuid.UUID, item: AnomalyCreate
) -> bool:
    values = anomaly_row(analysis_id, cell_id, item)
    stored = session.get(Anomaly, item.id, populate_existing=True)
    grew = stored is not None and item.ended_at > stored.ended_at
    if stored is None:
        insert_rows(session, Anomaly, [values])
    else:
        fixed = {name: value for name, value in values.items() if name not in ("ended_at", "max_score")}
        _same(stored, fixed, f"Anomalia {item.id}")
        if grew:  # uma entrega repetida pode trazer um fim mais antigo
            stored.ended_at, stored.max_score = item.ended_at, item.max_score
            session.flush()

    known = {
        assessment.stage: assessment
        for assessment in session.scalars(select(RiskAssessment).where(RiskAssessment.anomaly_id == item.id))
    }
    new = []
    for assessment in item.assessments:
        row = assessment_row(item.id, assessment)
        if assessment.stage in known:
            del row["id"]
            _same(known[assessment.stage], row, f"Avaliação {assessment.stage} da anomalia {item.id}")
        else:
            new.append(row)
    if not new:
        return stored is None or grew

    stages = {row["stage"] for row in new}
    insert_rows(session, RiskAssessment, new)
    explanations = [explanation_row(item.id, e) for e in item.explanations if e.stage in stages]
    insert_rows(session, Explanation, explanations)
    _apply_rules(session, analysis_id, cell_id, item, stages)
    return True


def _apply_rules(
    session: Session, analysis_id: uuid.UUID, cell_id: uuid.UUID, item: AnomalyCreate, stages: set
) -> None:
    stored = _load_incidents(session, analysis_id, cell_id)
    timeline = CellTimeline([planned for _, planned in stored], _latest_assessments(session, stored))
    spec = anomaly_spec(cell_id, item)
    for assessment in spec.assessments:
        if assessment.stage in stages:
            timeline.apply(spec, assessment)
    for incident, planned in stored:
        for name in MUTABLE:
            setattr(incident, name, getattr(planned, name))
    session.flush()
    insert_members_and_events(session, timeline.incidents[: len(stored)])
    insert_incidents(session, analysis_id, timeline.incidents[len(stored) :])


def _load_incidents(
    session: Session, analysis_id: uuid.UUID, cell_id: uuid.UUID
) -> list[tuple[Incident, PlannedIncident]]:
    """Bloqueados ate o commit: uma mudanca de status do operador espera, e a que ja foi feita e enxergada."""
    incidents = session.scalars(
        select(Incident)
        .where(Incident.analysis_run_id == analysis_id, Incident.cell_id == cell_id)
        # Os passos chegam em ordem cronologica; no empate de opened_at, vale a ordem de criacao.
        .order_by(Incident.opened_at, Incident.created_at)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    ids = [incident.id for incident in incidents]
    members: dict[uuid.UUID, list[Any]] = defaultdict(list)
    rows = session.execute(
        select(IncidentAnomaly.incident_id, Anomaly.id, Anomaly.ended_at)
        .join(Anomaly, Anomaly.id == IncidentAnomaly.anomaly_id)
        .where(IncidentAnomaly.incident_id.in_(ids))
        .order_by(Anomaly.started_at)
    )
    for incident_id, anomaly_id, ended_at in rows:
        members[incident_id].append((anomaly_id, ended_at))
    sequences = dict(
        session.execute(
            select(IncidentEvent.incident_id, func.max(IncidentEvent.sequence))
            .where(IncidentEvent.incident_id.in_(ids))
            .group_by(IncidentEvent.incident_id)
        ).all()
    )
    return [
        (
            incident,
            PlannedIncident(
                id=incident.id,
                cell_id=cell_id,
                classification=incident.classification,
                severity=incident.severity,
                risk_score=incident.risk_score,
                opened_at=incident.opened_at,
                status=incident.status,
                closed_at=incident.closed_at,
                anomalies=[anomaly for anomaly, _ in members[incident.id]],
                last_end=max(end for _, end in members[incident.id]),
                sequence=sequences[incident.id],
            ),
        )
        for incident in incidents
    ]


def _latest_assessments(
    session: Session, stored: list[tuple[Incident, PlannedIncident]]
) -> dict[uuid.UUID, AssessmentSpec]:
    ids = [anomaly for _, planned in stored for anomaly in planned.anomalies]
    rows = session.scalars(
        select(RiskAssessment)
        .ext(distinct_on(RiskAssessment.anomaly_id))
        .where(RiskAssessment.anomaly_id.in_(ids))
        .order_by(RiskAssessment.anomaly_id, RiskAssessment.assessed_at.desc())
    )
    return {
        row.anomaly_id: AssessmentSpec(
            row.stage, row.assessed_at, row.classification, row.score, row.severity
        )
        for row in rows
    }


def _same(stored: Any, values: dict[str, Any], what: str) -> None:
    if different := [name for name, value in values.items() if getattr(stored, name) != value]:
        raise ConflictError(f"{what} já existe com conteúdo diferente: {', '.join(different)}")

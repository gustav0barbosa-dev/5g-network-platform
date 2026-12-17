import hashlib
import json
import uuid
from typing import Any

from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.modules.analyses.models import AnalysisRun, Anomaly, Explanation, ModelVersion, RiskAssessment
from app.modules.analyses.schemas import AnalysisCreate
from app.modules.cells.service import find_cell_ids
from app.modules.incidents.models import Incident, IncidentAnomaly, IncidentEvent
from app.modules.incidents.rules import AnomalySpec, AssessmentSpec, plan_incidents
from app.modules.simulations.models import SimulationRun


def register_analysis(session: Session, data: AnalysisCreate) -> tuple[AnalysisRun, bool]:
    """Grava a analise, as anomalias e os incidentes em uma transacao. False: o mesmo conteudo ja existia.

    Reenviar uma analise identica nao refaz os incidentes: o que o operador mudou continua valendo.
    """
    codes = {anomaly.cell_code for anomaly in data.anomalies}
    cell_ids = find_cell_ids(session, codes)
    if missing := sorted(codes - cell_ids.keys()):
        raise NotFoundError(f"Células não encontradas: {', '.join(missing)}")
    if session.get(SimulationRun, data.simulation_run_id) is None:
        raise NotFoundError(f"Simulação não encontrada: {data.simulation_run_id}")
    content = _content_sha256(data)
    try:
        model_id = _model_version(session, data)
        created = session.scalar(
            pg_insert(AnalysisRun.__table__)
            .values(
                id=data.id,
                model_version_id=model_id,
                simulation_run_id=data.simulation_run_id,
                risk_policy_version=data.risk_policy_version,
                started_at=data.started_at,
                ended_at=data.ended_at,
                content_sha256=content,
            )
            .on_conflict_do_nothing(index_elements=["id"])
            .returning(AnalysisRun.__table__.c.id)
        )
        if created:
            _insert_content(session, data, cell_ids)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        sqlstate = getattr(exc.orig, "sqlstate", None)
        if sqlstate == "23505":  # unique_violation
            raise ConflictError("Há anomalias com id já usado em outra análise") from exc
        if sqlstate == "23503":  # foreign_key_violation
            raise ConflictError(
                "Uma célula ou a simulação foi excluída durante o registro da análise"
            ) from exc
        raise
    except Exception:
        session.rollback()
        raise
    run = session.get(AnalysisRun, data.id)
    if not created and run.content_sha256 != content:
        raise ConflictError(f"Análise {data.id} já existe com conteúdo diferente")
    return run, bool(created)


def _content_sha256(data: AnalysisCreate) -> str:
    text = json.dumps(data.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def _model_version(session: Session, data: AnalysisCreate) -> uuid.UUID:
    """Uma linha por SHA-256 de artefato. Com o mesmo SHA-256 em outra transacao, o INSERT espera por ela."""
    model = data.model_version
    session.execute(
        pg_insert(ModelVersion.__table__)
        .values(id=uuid.uuid4(), **model.model_dump())
        .on_conflict_do_nothing(index_elements=["artifact_sha256"])
    )
    stored = session.scalar(select(ModelVersion).where(ModelVersion.artifact_sha256 == model.artifact_sha256))
    if (stored.name, stored.version, stored.details) != (model.name, model.version, model.details):
        raise ConflictError(f"Versão de modelo {model.artifact_sha256} já existe com outro conteúdo")
    return stored.id


def _insert_content(session: Session, data: AnalysisCreate, cell_ids: dict[str, uuid.UUID]) -> None:
    anomalies, assessments, explanations, specs = [], [], [], []
    for item in sorted(data.anomalies, key=lambda anomaly: anomaly.id):
        cell_id = cell_ids[item.cell_code]
        anomalies.append(
            {
                "id": item.id,
                "analysis_run_id": data.id,
                "cell_id": cell_id,
                **item.model_dump(include={"rule", "started_at", "confirmed_at", "ended_at", "max_score"}),
            }
        )
        for assessment in item.assessments:
            assessments.append(
                {
                    "id": uuid.uuid4(),
                    "anomaly_id": item.id,
                    **assessment.model_dump(exclude={"components"}),
                    **assessment.components.model_dump(),
                }
            )
        explanations += [
            {"id": uuid.uuid4(), "anomaly_id": item.id, **explanation.model_dump()}
            for explanation in item.explanations
        ]
        specs.append(
            AnomalySpec(
                item.id,
                cell_id,
                item.started_at,
                item.ended_at,
                tuple(
                    AssessmentSpec(a.stage, a.assessed_at, a.classification, a.score, a.severity)
                    for a in item.assessments
                ),
            )
        )
    _insert(session, Anomaly, anomalies)
    _insert(session, RiskAssessment, assessments)
    _insert(session, Explanation, explanations)
    planned = plan_incidents(specs)
    _insert(
        session,
        Incident,
        [
            {
                "id": incident.id,
                "analysis_run_id": data.id,
                "cell_id": incident.cell_id,
                "classification": incident.classification,
                "status": incident.status,
                "severity": incident.severity,
                "risk_score": incident.risk_score,
                "opened_at": incident.opened_at,
                "closed_at": incident.closed_at,
            }
            for incident in planned
        ],
    )
    _insert(
        session,
        IncidentAnomaly,
        [{"incident_id": i.id, "anomaly_id": anomaly} for i in planned for anomaly in i.anomalies],
    )
    _insert(
        session,
        IncidentEvent,
        [{"id": uuid.uuid4(), "incident_id": i.id, **event} for i in planned for event in i.events],
    )


def _insert(session: Session, model, rows: list[dict[str, Any]]) -> None:
    if rows:
        session.execute(insert(model.__table__), rows)

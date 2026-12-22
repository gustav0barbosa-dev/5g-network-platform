import hashlib
import json
import uuid
from collections import defaultdict
from datetime import datetime
from typing import Any

from sqlalchemy import func, insert, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.modules.analyses import risk_policy
from app.modules.analyses.models import (
    AnalysisRun,
    Anomaly,
    Classification,
    Explanation,
    ModelVersion,
    RiskAssessment,
    Severity,
)
from app.modules.analyses.schemas import (
    AnalysisCreate,
    AnalysisRead,
    AnomalyCreate,
    AnomalyDetail,
    AnomalyRead,
    AssessmentCreate,
    AssessmentRead,
    ExplanationCreate,
    ExplanationRead,
    ModelVersionCreate,
    ModelVersionRead,
)
from app.modules.cells.models import Cell
from app.modules.cells.service import find_cell_ids
from app.modules.incidents.models import Incident, IncidentAnomaly, IncidentEvent
from app.modules.incidents.rules import AnomalySpec, AssessmentSpec, PlannedIncident, plan_incidents
from app.modules.simulations.models import SimulationRun


def register_analysis(session: Session, data: AnalysisCreate) -> tuple[AnalysisRun, bool]:
    """Grava a analise, as anomalias e os incidentes em uma transacao. False: o mesmo conteudo ja existia.

    Reenviar uma analise identica nao refaz os incidentes: o que o operador mudou continua valendo.
    """
    cell_ids = find_references(session, data)
    content = _content_sha256(data)
    try:
        model_id = ensure_model_version(session, data)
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


def find_references(session: Session, data: AnalysisCreate) -> dict[str, uuid.UUID]:
    """Ids das celulas das anomalias. Erro se faltar alguma, ou a simulacao."""
    codes = {anomaly.cell_code for anomaly in data.anomalies}
    cell_ids = find_cell_ids(session, codes)
    if missing := sorted(codes - cell_ids.keys()):
        raise NotFoundError(f"Células não encontradas: {', '.join(missing)}")
    if session.get(SimulationRun, data.simulation_run_id) is None:
        raise NotFoundError(f"Simulação não encontrada: {data.simulation_run_id}")
    return cell_ids


def _content_sha256(data: AnalysisCreate) -> str:
    text = json.dumps(data.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def ensure_model_version(session: Session, data: AnalysisCreate) -> uuid.UUID:
    return insert_model_version(session, data.model_version)


def insert_model_version(session: Session, model: ModelVersionCreate) -> uuid.UUID:
    """Uma linha por SHA-256 de artefato. Com o mesmo SHA-256 em outra transacao, o INSERT espera por ela.

    Uma versao nova nasce candidata: usar um artefato em uma analise nao o torna ativo.
    """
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
        anomalies.append(anomaly_row(data.id, cell_id, item))
        assessments += [assessment_row(item.id, assessment) for assessment in item.assessments]
        explanations += [explanation_row(item.id, explanation) for explanation in item.explanations]
        specs.append(anomaly_spec(cell_id, item))
    insert_rows(session, Anomaly, anomalies)
    insert_rows(session, RiskAssessment, assessments)
    insert_rows(session, Explanation, explanations)
    insert_incidents(session, data.id, plan_incidents(specs))


def anomaly_row(analysis_id: uuid.UUID, cell_id: uuid.UUID, item: AnomalyCreate) -> dict[str, Any]:
    fields = {"rule", "started_at", "confirmed_at", "ended_at", "max_score"}
    return {
        "id": item.id,
        "analysis_run_id": analysis_id,
        "cell_id": cell_id,
        **item.model_dump(include=fields),
    }


def assessment_row(anomaly_id: uuid.UUID, item: AssessmentCreate) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "anomaly_id": anomaly_id,
        **item.model_dump(exclude={"components"}),
        **item.components.model_dump(),
    }


def explanation_row(anomaly_id: uuid.UUID, item: ExplanationCreate) -> dict[str, Any]:
    return {"id": uuid.uuid4(), "anomaly_id": anomaly_id, **item.model_dump()}


def anomaly_spec(cell_id: uuid.UUID, item: AnomalyCreate) -> AnomalySpec:
    return AnomalySpec(
        item.id,
        cell_id,
        item.started_at,
        item.ended_at,
        tuple(
            AssessmentSpec(a.stage, a.assessed_at, a.classification, a.score, a.severity)
            for a in item.assessments
        ),
    )


def insert_incidents(session: Session, analysis_id: uuid.UUID, planned: list[PlannedIncident]) -> None:
    columns = (
        "id",
        "cell_id",
        "classification",
        "status",
        "severity",
        "risk_score",
        "opened_at",
        "closed_at",
    )
    rows = [{"analysis_run_id": analysis_id, **{name: getattr(i, name) for name in columns}} for i in planned]
    insert_rows(session, Incident, rows)
    insert_members_and_events(session, planned)


def insert_members_and_events(session: Session, planned: list[PlannedIncident]) -> None:
    """Somente o que as regras acrescentaram agora aos incidentes."""
    members = [{"incident_id": i.id, "anomaly_id": anomaly} for i in planned for anomaly in i.added]
    insert_rows(session, IncidentAnomaly, members)
    events = [{"id": uuid.uuid4(), "incident_id": i.id, **event} for i in planned for event in i.events]
    insert_rows(session, IncidentEvent, events)


def insert_rows(session: Session, model, rows: list[dict[str, Any]]) -> None:
    if rows:
        session.execute(insert(model.__table__), rows)


def current_assessment():
    """A avaliacao mais recente de cada anomalia: final, se houver; senao, confirmation."""
    return (
        select(RiskAssessment)
        .ext(distinct_on(RiskAssessment.anomaly_id))
        .order_by(RiskAssessment.anomaly_id, RiskAssessment.stage.desc())
        .subquery()
    )


def list_analyses(session: Session, *, limit: int = 100, offset: int = 0) -> list[AnalysisRead]:
    query = select(AnalysisRun).order_by(AnalysisRun.created_at.desc(), AnalysisRun.id)
    runs = session.scalars(query.limit(limit).offset(offset)).all()
    return _with_totals(session, runs)


def get_analysis(session: Session, analysis_id: uuid.UUID) -> AnalysisRead:
    return _with_totals(session, [get_analysis_run(session, analysis_id)])[0]


def _with_totals(session: Session, runs) -> list[AnalysisRead]:
    """Totais de todas as analises da pagina em quatro consultas, qualquer que seja o tamanho dela."""
    ids = [run.id for run in runs]
    current = current_assessment()
    grouped = {name: defaultdict(dict) for name in ("classification", "severity")}
    for name in grouped:
        column = current.c[name]
        rows = session.execute(
            select(Anomaly.analysis_run_id, column, func.count())
            .join(current, current.c.anomaly_id == Anomaly.id)
            .where(Anomaly.analysis_run_id.in_(ids))
            .group_by(Anomaly.analysis_run_id, column)
        )
        for run_id, value, total in rows:
            grouped[name][run_id][str(value)] = total
    incidents = dict(
        session.execute(
            select(Incident.analysis_run_id, func.count())
            .where(Incident.analysis_run_id.in_(ids))
            .group_by(Incident.analysis_run_id)
        ).all()
    )
    models = {
        model.id: model
        for model in session.scalars(
            select(ModelVersion).where(ModelVersion.id.in_({run.model_version_id for run in runs}))
        )
    }
    return [
        AnalysisRead(
            id=run.id,
            model_version=ModelVersionRead.model_validate(models[run.model_version_id]),
            simulation_run_id=run.simulation_run_id,
            risk_policy_version=run.risk_policy_version,
            mode=run.mode,
            status=run.status,
            started_at=run.started_at,
            ended_at=run.ended_at,
            created_at=run.created_at,
            anomalies=sum(grouped["classification"][run.id].values()),
            by_classification={
                c.value: grouped["classification"][run.id].get(c.value, 0) for c in Classification
            },
            by_severity={s.value: grouped["severity"][run.id].get(s.value, 0) for s in Severity},
            incidents=incidents.get(run.id, 0),
        )
        for run in runs
    ]


def anomaly_query():
    """Anomalias com a avaliacao mais recente, o codigo da celula e o incidente, em uma consulta."""
    current = current_assessment()
    query = (
        select(
            Anomaly.id,
            Anomaly.analysis_run_id,
            Anomaly.cell_id,
            Cell.cell_code,
            Anomaly.rule,
            Anomaly.started_at,
            Anomaly.confirmed_at,
            Anomaly.ended_at,
            Anomaly.max_score,
            current.c.classification,
            current.c.score,
            current.c.severity,
            IncidentAnomaly.incident_id,
        )
        .join(Cell, Cell.id == Anomaly.cell_id)
        .join(current, current.c.anomaly_id == Anomaly.id)
        .outerjoin(IncidentAnomaly, IncidentAnomaly.anomaly_id == Anomaly.id)
    )
    return query, current


def list_anomalies(
    session: Session,
    analysis_run_id: uuid.UUID,
    *,
    cell_id: uuid.UUID | None = None,
    classification: Classification | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    min_score: float | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[AnomalyRead]:
    get_analysis_run(session, analysis_run_id)
    query, current = anomaly_query()
    query = query.where(Anomaly.analysis_run_id == analysis_run_id)
    if cell_id is not None:
        query = query.where(Anomaly.cell_id == cell_id)
    if classification is not None:
        query = query.where(current.c.classification == classification)
    if start is not None:
        query = query.where(Anomaly.ended_at > start)
    if end is not None:
        query = query.where(Anomaly.started_at < end)
    if min_score is not None:
        query = query.where(current.c.score >= min_score)
    rows = session.execute(query.order_by(Anomaly.started_at, Anomaly.id).limit(limit).offset(offset)).all()
    return [AnomalyRead.model_validate(row, from_attributes=True) for row in rows]


def get_anomaly(session: Session, anomaly_id: uuid.UUID) -> AnomalyDetail:
    query, _ = anomaly_query()
    row = session.execute(query.where(Anomaly.id == anomaly_id)).one_or_none()
    if row is None:
        raise NotFoundError(f"Anomalia não encontrada: {anomaly_id}")
    assessments = session.scalars(
        select(RiskAssessment)
        .where(RiskAssessment.anomaly_id == anomaly_id)
        .order_by(RiskAssessment.assessed_at)
    ).all()
    explanations = session.scalars(
        select(Explanation)
        .where(Explanation.anomaly_id == anomaly_id)
        .order_by(Explanation.stage, Explanation.method)
    ).all()
    version = get_analysis_run(session, row.analysis_run_id).risk_policy_version
    return AnomalyDetail(
        **AnomalyRead.model_validate(row, from_attributes=True).model_dump(),
        assessments=[_read_assessment(item, version) for item in assessments],
        explanations=[ExplanationRead.model_validate(item) for item in explanations],
    )


def _read_assessment(item: RiskAssessment, version: str) -> AssessmentRead:
    components = {name: getattr(item, name) for name in risk_policy.COMPONENTS}
    columns = {name: getattr(item, name) for name in AssessmentRead.model_fields if hasattr(item, name)}
    return AssessmentRead(**columns, points=risk_policy.contributions(version, components))


def get_analysis_run(session: Session, analysis_id: uuid.UUID) -> AnalysisRun:
    run = session.get(AnalysisRun, analysis_id)
    if run is None:
        raise NotFoundError(f"Análise não encontrada: {analysis_id}")
    return run

"""Grava e resume o desempenho das versoes de modelo. As contas sao feitas no analytics; aqui so as razoes."""

import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.modules.analyses.models import AnalysisRun, ModelVersion
from app.modules.analyses.service import insert_model_version
from app.modules.model_monitoring.models import (
    DataDriftReport,
    EvaluationScope,
    ModelEvaluation,
    ModelInferenceStat,
)
from app.modules.model_monitoring.schemas import (
    DriftReportRead,
    DriftReportsReplace,
    DriftSummary,
    EvaluationRead,
    EvaluationsReplace,
    InferenceStatCreate,
    LatencySummary,
    ModelPerformance,
    ScopeSummary,
)


def rates(*, events: int, detected: int, alerts: int, false: int, outage_only: int, cell_days: float) -> dict:
    """Precision por alerta, recall por evento. None onde nao ha base: sem alertas, sem precision."""
    judged = alerts - outage_only
    precision = (judged - false) / judged if judged else None
    recall = detected / events if events else None
    f1 = None
    if precision is not None and recall is not None:
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "false_alerts_per_cell_day": false / cell_days,
    }


def replace_evaluations(session: Session, data: EvaluationsReplace) -> list[EvaluationRead]:
    """Substitui as avaliacoes da analise. A versao e a simulacao vem da propria analise."""
    try:
        run = _locked_run(session, data.analysis_run_id)
        session.execute(delete(ModelEvaluation).where(ModelEvaluation.analysis_run_id == run.id))
        for item in data.evaluations:
            session.add(
                ModelEvaluation(
                    model_version_id=run.model_version_id,
                    analysis_run_id=run.id,
                    simulation_run_id=run.simulation_run_id,
                    **item.model_dump(),
                )
            )
        session.commit()
    except Exception:
        session.rollback()
        raise
    return list_evaluations(session, analysis_run_id=run.id)


def list_evaluations(
    session: Session,
    *,
    model_version_id: uuid.UUID | None = None,
    analysis_run_id: uuid.UUID | None = None,
    scope: EvaluationScope | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[EvaluationRead]:
    query = select(ModelEvaluation).order_by(
        ModelEvaluation.period_start.desc(), ModelEvaluation.analysis_run_id, ModelEvaluation.scope
    )
    if model_version_id is not None:
        query = query.where(ModelEvaluation.model_version_id == model_version_id)
    if analysis_run_id is not None:
        query = query.where(ModelEvaluation.analysis_run_id == analysis_run_id)
    if scope is not None:
        query = query.where(ModelEvaluation.scope == scope)
    return [_evaluation(item) for item in session.scalars(query.limit(limit).offset(offset))]


def record_inference(session: Session, data: InferenceStatCreate) -> bool:
    """False se a janela ja estava gravada, igual."""
    values = data.model_dump(exclude={"model_version"})
    try:
        model_id = insert_model_version(session, data.model_version)
        created = session.scalar(
            pg_insert(ModelInferenceStat.__table__)
            .values(model_version_id=model_id, **values)
            .on_conflict_do_nothing(index_elements=["id"])
            .returning(ModelInferenceStat.__table__.c.id)
        )
        if not created:
            stored = session.get(ModelInferenceStat, data.id)
            same = stored.model_version_id == model_id and all(
                getattr(stored, name) == value for name, value in values.items() if name != "id"
            )
            if not same:
                raise ConflictError(f"Janela {data.id} já gravada com outro conteúdo")
        session.commit()
    except Exception:
        session.rollback()
        raise
    return bool(created)


def performance(session: Session, model_id: uuid.UUID) -> ModelPerformance:
    if session.get(ModelVersion, model_id) is None:
        raise NotFoundError(f"Versão de modelo não encontrada: {model_id}")
    return ModelPerformance(
        model_version_id=model_id,
        scopes=_scopes(session, model_id),
        latency=_latency(session, model_id),
        drift=_drift(session, model_id),
    )


def replace_drift_reports(session: Session, data: DriftReportsReplace) -> list[DriftReportRead]:
    try:
        run = _locked_run(session, data.analysis_run_id)
        session.execute(delete(DataDriftReport).where(DataDriftReport.analysis_run_id == run.id))
        for item in data.reports:
            session.add(
                DataDriftReport(
                    model_version_id=run.model_version_id,
                    analysis_run_id=run.id,
                    simulation_run_id=run.simulation_run_id,
                    **item.model_dump(),
                )
            )
        session.commit()
    except Exception:
        session.rollback()
        raise
    return list_drift_reports(session, analysis_run_id=run.id, limit=len(data.reports))


def list_drift_reports(
    session: Session,
    *,
    model_version_id: uuid.UUID | None = None,
    analysis_run_id: uuid.UUID | None = None,
    alert: bool | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[DriftReportRead]:
    query = select(DataDriftReport).order_by(
        DataDriftReport.created_at.desc(),
        DataDriftReport.analysis_run_id,
        DataDriftReport.kind,
        DataDriftReport.variable,
        DataDriftReport.metric,
    )
    if model_version_id is not None:
        query = query.where(DataDriftReport.model_version_id == model_version_id)
    if analysis_run_id is not None:
        query = query.where(DataDriftReport.analysis_run_id == analysis_run_id)
    if alert is not None:
        query = query.where(DataDriftReport.alert == alert)
    return [
        DriftReportRead.model_validate(item) for item in session.scalars(query.limit(limit).offset(offset))
    ]


def _locked_run(session: Session, analysis_run_id: uuid.UUID) -> AnalysisRun:
    """Bloqueia a analise: dois envios simultaneos para ela substituem um depois do outro."""
    run = session.scalar(select(AnalysisRun).where(AnalysisRun.id == analysis_run_id).with_for_update())
    if run is None:
        raise NotFoundError(f"Análise não encontrada: {analysis_run_id}")
    return run


def _evaluation(item: ModelEvaluation) -> EvaluationRead:
    return EvaluationRead(
        **{name: getattr(item, name) for name in EvaluationRead.model_fields if hasattr(item, name)},
        **rates(
            events=item.events,
            detected=item.events_detected,
            alerts=item.alerts,
            false=item.false_alerts,
            outage_only=item.outage_only_alerts,
            cell_days=item.cell_days,
        ),
    )


def _scopes(session: Session, model_id: uuid.UUID) -> dict[EvaluationScope, ScopeSummary]:
    e = ModelEvaluation
    rows = session.execute(
        select(
            e.scope,
            func.count(),
            func.min(e.period_start),
            func.max(e.period_end),
            func.sum(e.cell_days),
            func.sum(e.events),
            func.sum(e.events_detected),
            func.sum(e.alerts),
            func.sum(e.false_alerts),
            func.sum(e.outage_only_alerts),
        )
        .where(e.model_version_id == model_id)
        .group_by(e.scope)
    )
    result = {}
    for scope, analyses, start, end, cell_days, events, detected, alerts, false, outage_only in rows:
        counts = {
            "events": int(events),
            "events_detected": int(detected),
            "alerts": int(alerts),
            "false_alerts": int(false),
            "outage_only_alerts": int(outage_only),
        }
        result[scope] = ScopeSummary(
            analyses=analyses,
            period_start=start,
            period_end=end,
            cell_days=cell_days,
            **counts,
            **rates(
                events=counts["events"],
                detected=counts["events_detected"],
                alerts=counts["alerts"],
                false=counts["false_alerts"],
                outage_only=counts["outage_only_alerts"],
                cell_days=cell_days,
            ),
        )
    return result


def _latency(session: Session, model_id: uuid.UUID) -> LatencySummary | None:
    s = ModelInferenceStat
    windows, inferences, measurements, total, worst, p95, last = session.execute(
        select(
            func.count(),
            func.sum(s.inferences),
            func.sum(s.measurements),
            func.sum(s.total_seconds),
            func.max(s.max_seconds),
            func.max(s.p95_seconds),
            func.max(s.window_end),
        ).where(s.model_version_id == model_id)
    ).one()
    if not windows:
        return None
    return LatencySummary(
        windows=windows,
        inferences=inferences,
        measurements=measurements,
        mean_seconds=total / inferences,
        mean_ms_per_measurement=1000 * total / measurements if measurements else None,
        max_seconds=worst,
        worst_p95_seconds=p95,
        last_window_end=last,
    )


def _drift(session: Session, model_id: uuid.UUID) -> DriftSummary | None:
    latest = session.execute(
        select(DataDriftReport.analysis_run_id, DataDriftReport.current_start, DataDriftReport.current_end)
        .where(DataDriftReport.model_version_id == model_id)
        .order_by(DataDriftReport.created_at.desc(), DataDriftReport.analysis_run_id)
        .limit(1)
    ).first()
    if latest is None:
        return None
    flagged = session.execute(
        select(DataDriftReport.kind, DataDriftReport.variable).where(
            DataDriftReport.analysis_run_id == latest[0], DataDriftReport.alert
        )
    ).all()
    return DriftSummary(
        analysis_run_id=latest[0],
        current_start=latest[1],
        current_end=latest[2],
        alerts=len(flagged),
        variables_with_alert=sorted({f"{kind}:{variable}" for kind, variable in flagged}),
    )

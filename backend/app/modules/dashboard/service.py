import uuid
from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.analyses import risk_policy
from app.modules.analyses.models import Anomaly, Severity
from app.modules.analyses.schemas import AnomalyRead
from app.modules.analyses.service import anomaly_query, current_assessment, get_analysis_run
from app.modules.cells.models import Cell
from app.modules.cells.service import get_stats
from app.modules.dashboard.schemas import (
    Composition,
    Overview,
    RegionOverview,
    RiskiestAnomaly,
    RiskSummary,
    ScoreBin,
)
from app.modules.incidents.models import FINAL_STATUSES, Incident, IncidentStatus
from app.modules.regions.schemas import RegionRead
from app.modules.regions.service import list_regions

BIN = 10
ACTIVE = Incident.status.not_in(FINAL_STATUSES)


def get_overview(session: Session, analysis_run_id: uuid.UUID | None) -> Overview:
    """Sem analise, so a rede cadastrada: incidentes pertencem sempre a uma analise."""
    if analysis_run_id is not None:
        get_analysis_run(session, analysis_run_id)
    mine = Incident.analysis_run_id == analysis_run_id
    statuses = dict(
        session.execute(select(Incident.status, func.count()).where(mine).group_by(Incident.status)).all()
    )
    severities = dict(
        session.execute(
            select(Incident.severity, func.count()).where(mine, ACTIVE).group_by(Incident.severity)
        ).all()
    )
    cells = dict(session.execute(select(Cell.region_id, func.count()).group_by(Cell.region_id)).all())
    risks = {
        region_id: (total, average, highest)
        for region_id, total, average, highest in session.execute(
            select(Cell.region_id, func.count(), func.avg(Incident.risk_score), func.max(Incident.risk_score))
            .join(Cell, Cell.id == Incident.cell_id)
            .where(mine, ACTIVE)
            .group_by(Cell.region_id)
        )
    }
    active = sum(total for total, _, _ in risks.values())
    regions = []
    for region in list_regions(session):
        total, average, highest = risks.get(region.id, (0, None, None))
        regions.append(
            RegionOverview(
                region=RegionRead.model_validate(region),
                cells=cells.get(region.id, 0),
                active_incidents=total,
                average_risk=_rounded(average),
                max_risk=_rounded(highest),
            )
        )
    return Overview(
        analysis_run_id=analysis_run_id,
        cells=get_stats(session),
        active_incidents=active,
        active_by_severity={item: severities.get(item, 0) for item in Severity},
        incidents_by_status={item.value: statuses.get(item, 0) for item in IncidentStatus},
        average_risk=_rounded(sum(t * a for t, a, _ in risks.values()) / active) if active else None,
        regions=regions,
    )


def get_risk_summary(session: Session, analysis_run_id: uuid.UUID, *, top: int = 10) -> RiskSummary:
    run = get_analysis_run(session, analysis_run_id)
    version = run.risk_policy_version
    # Uma linha por anomalia; sao no maximo 10 mil por analise.
    current = current_assessment()
    rows = session.execute(
        select(
            Anomaly.id,
            current.c.score,
            current.c.severity,
            *(current.c[name] for name in risk_policy.COMPONENTS),
        )
        .join(current, current.c.anomaly_id == Anomaly.id)
        .where(Anomaly.analysis_run_id == analysis_run_id)
    ).all()
    points = {
        row.id: risk_policy.contributions(
            version, {name: getattr(row, name) for name in risk_policy.COMPONENTS}
        )
        for row in rows
    }
    bins, members = [0] * (100 // BIN), defaultdict(list)
    for row in rows:
        bins[min(int(row.score // BIN), len(bins) - 1)] += 1
        members[row.severity].append(row.id)
    query, latest = anomaly_query()
    riskiest = session.execute(
        query.where(Anomaly.analysis_run_id == analysis_run_id)
        .order_by(latest.c.score.desc(), Anomaly.started_at, Anomaly.id)
        .limit(top)
    ).all()
    return RiskSummary(
        analysis_run_id=analysis_run_id,
        risk_policy_version=version,
        weights=risk_policy.POLICIES[version]["weights"],
        anomalies=len(rows),
        average_score=_rounded(sum(row.score for row in rows) / len(rows)) if rows else None,
        by_severity={item: len(members[item]) for item in Severity},
        histogram=[
            ScoreBin(lower=BIN * i, upper=BIN * (i + 1), anomalies=total) for i, total in enumerate(bins)
        ],
        composition=[
            Composition(
                severity=item,
                anomalies=len(members[item]),
                points={
                    name: _rounded(sum(points[i][name] for i in members[item]) / len(members[item]))
                    for name in risk_policy.COMPONENTS
                },
            )
            for item in reversed(Severity)
            if members[item]
        ],
        top=[
            RiskiestAnomaly(
                **AnomalyRead.model_validate(row, from_attributes=True).model_dump(), points=points[row.id]
            )
            for row in riskiest
        ],
    )


def _rounded(value) -> float | None:
    return None if value is None else round(float(value), 2)

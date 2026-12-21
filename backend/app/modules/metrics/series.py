"""Series agregadas no banco, com limite de pontos: o grafico nunca recebe mais do que consegue mostrar."""

import uuid
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import InvalidInputError
from app.modules.analyses.service import get_analysis_run
from app.modules.cells.service import get_cell
from app.modules.metrics.models import NetworkMetric
from app.modules.references.service import find_band
from app.modules.simulations.service import get_simulation

MAX_POINTS = 1500
ORIGIN = datetime(2000, 1, 1, tzinfo=UTC)
AVERAGED = (
    "rsrp",
    "sinr",
    "throughput_dl",
    "throughput_ul",
    "latency_ms",
    "packet_loss",
    "prb_utilization",
    "active_connections",
    "handover_success_rate",
    "availability",
)


class Bucket(StrEnum):
    FIVE_MINUTES = "5m"
    HOUR = "1h"
    DAY = "1d"


WIDTH = {
    Bucket.FIVE_MINUTES: timedelta(minutes=5),
    Bucket.HOUR: timedelta(hours=1),
    Bucket.DAY: timedelta(days=1),
}


class ExpectedRange(BaseModel):
    low: float
    median: float
    high: float


class SeriesPoint(BaseModel):
    """Media das medicoes do intervalo que comeca em timestamp. Sem medicao, nao ha ponto."""

    timestamp: datetime
    samples: int
    rsrp: float | None
    sinr: float | None
    throughput_dl: float | None
    throughput_ul: float | None
    latency_ms: float | None
    packet_loss: float | None
    prb_utilization: float | None
    active_connections: float | None
    handover_success_rate: float | None
    availability: float
    expected: dict[str, ExpectedRange] = Field(
        description="Faixa da referência sazonal por indicador; vazia sem referência ou por dia"
    )


class MetricSeries(BaseModel):
    cell_id: uuid.UUID
    cell_code: str
    bucket: Bucket
    points: list[SeriesPoint]


def get_series(
    session: Session,
    cell_id: uuid.UUID,
    *,
    bucket: Bucket,
    start: datetime,
    end: datetime,
    simulation_run_id: uuid.UUID | None = None,
    analysis_run_id: uuid.UUID | None = None,
) -> MetricSeries:
    """A analise, quando informada, define a simulacao e o modelo da faixa esperada."""
    if start >= end:
        raise InvalidInputError("start deve ser anterior a end")
    if (end - start) / WIDTH[bucket] > MAX_POINTS:
        raise InvalidInputError(f"Período longo demais para {bucket}: o máximo é {MAX_POINTS} pontos")
    cell = get_cell(session, cell_id)
    band = None
    if analysis_run_id is not None:
        run = get_analysis_run(session, analysis_run_id)
        if simulation_run_id not in (None, run.simulation_run_id):
            raise InvalidInputError("A análise é de outra simulação")
        simulation_run_id = run.simulation_run_id
        # Um dia mistura 24 horas diferentes: nao ha uma faixa esperada so.
        if bucket != Bucket.DAY:
            band = find_band(session, run.model_version_id, cell_id)
    elif simulation_run_id is not None:
        get_simulation(session, simulation_run_id)

    moment = func.date_bin(WIDTH[bucket], NetworkMetric.timestamp, ORIGIN).label("moment")
    averages = [func.avg(getattr(NetworkMetric, name)).label(name) for name in AVERAGED]
    query = (
        select(moment, func.count().label("samples"), *averages)
        .where(
            NetworkMetric.cell_id == cell_id,
            NetworkMetric.timestamp >= start,
            NetworkMetric.timestamp < end,
        )
        .group_by(moment)
        .order_by(moment)
    )
    if simulation_run_id is not None:
        query = query.where(NetworkMetric.simulation_run_id == simulation_run_id)
    points = [
        SeriesPoint(
            timestamp=row.moment,
            samples=row.samples,
            expected=band.at(row.moment) if band else {},
            **{name: _rounded(getattr(row, name)) for name in AVERAGED},
        )
        for row in session.execute(query)
    ]
    return MetricSeries(cell_id=cell.id, cell_code=cell.cell_code, bucket=bucket, points=points)


def _rounded(value) -> float | None:
    return None if value is None else round(float(value), 3)

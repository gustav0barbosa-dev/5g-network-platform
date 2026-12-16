import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import InvalidInputError
from app.modules.cells.service import get_cell
from app.modules.metrics.models import NetworkMetric


def list_metrics(
    session: Session,
    cell_id: uuid.UUID,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int = 100,
    offset: int = 0,
) -> Sequence[NetworkMetric]:
    """Metricas da celula no periodo [start, end), em ordem crescente de timestamp."""
    if start is not None and end is not None and start >= end:
        raise InvalidInputError("start deve ser anterior a end")
    get_cell(session, cell_id)

    query = select(NetworkMetric).where(NetworkMetric.cell_id == cell_id)
    if start is not None:
        query = query.where(NetworkMetric.timestamp >= start)
    if end is not None:
        query = query.where(NetworkMetric.timestamp < end)
    # O desempate pela simulacao segue o indice unico e mantem a paginacao estavel.
    query = query.order_by(NetworkMetric.timestamp, NetworkMetric.simulation_run_id)
    return session.scalars(query.limit(limit).offset(offset)).all()

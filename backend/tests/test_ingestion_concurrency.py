"""Duas importacoes simultaneas precisam de conexoes e commits reais; por isso nao usa a fixture session."""

import io
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest
from sqlalchemy import delete, func, select

from app.infrastructure.database.session import SessionLocal
from app.modules.cells.models import Cell, CellStatus, Technology
from app.modules.ingestions.models import IngestionBatch
from app.modules.ingestions.service import ingest_file
from app.modules.metrics.models import NetworkMetric
from app.modules.regions.models import Region

HEADER = (
    "cell_code,timestamp,rsrp,sinr,throughput_dl,throughput_ul,latency_ms,"
    "packet_loss,prb_utilization,active_connections,availability\n"
)
ROWS = 5000


@pytest.fixture
def committed_cell(migrated_database):
    suffix = uuid.uuid4().hex[:8].upper()
    with SessionLocal.begin() as session:
        region = Region(name=f"Concorrência {suffix}", state="SP")
        cell = Cell(
            cell_code=f"CELL-{suffix}",
            region=region,
            technology=Technology.FIVE_G,
            status=CellStatus.ONLINE,
            latitude=0,
            longitude=0,
        )
        session.add(cell)
    yield cell
    with SessionLocal.begin() as session:
        session.execute(delete(NetworkMetric).where(NetworkMetric.cell_id == cell.id))
        session.execute(delete(IngestionBatch).where(IngestionBatch.filename.like(f"{suffix}%")))
        session.execute(delete(Cell).where(Cell.id == cell.id))
        session.execute(delete(Region).where(Region.id == region.id))


def test_simultaneous_imports_in_opposite_order_do_not_deadlock(committed_cell):
    start = datetime(2026, 1, 1, tzinfo=UTC)
    timestamps = [(start + timedelta(seconds=second)).isoformat() for second in range(ROWS)]
    rows = [f"{committed_cell.cell_code},{ts},-85,18,600,70,12,0.1,40,200,100\n" for ts in timestamps]
    suffix = committed_cell.cell_code.removeprefix("CELL-")
    barrier = Barrier(2)

    def run(name: str, lines: list[str]) -> IngestionBatch:
        content = io.BytesIO((HEADER + "".join(lines)).encode())
        with SessionLocal() as session:
            barrier.wait()
            return ingest_file(session, f"{suffix}-{name}.csv", content)

    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(run, "a", rows), pool.submit(run, "b", rows[::-1])]
        batches = [future.result() for future in futures]

    assert sum(batch.accepted for batch in batches) == ROWS
    assert sum(batch.duplicated for batch in batches) == ROWS
    with SessionLocal() as session:
        stored = select(func.count()).where(NetworkMetric.cell_id == committed_cell.id)
        assert session.scalar(stored) == ROWS

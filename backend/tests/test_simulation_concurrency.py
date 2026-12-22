"""Dois registros simultaneos precisam de conexoes e commits reais; por isso nao usa a fixture session."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from app.infrastructure.database.session import SessionLocal
from app.main import app
from app.modules.cells.models import Cell, CellStatus, Technology
from app.modules.regions.models import Region
from app.modules.simulations.models import SimulationEvent, SimulationRun

URL = "/api/v1/simulations"


@pytest.fixture
def payload(migrated_database, as_operator):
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
    run_id = uuid.uuid4()
    yield {
        "id": str(run_id),
        "scenario": "concorrencia",
        "parameters": {},
        "started_at": "2026-01-05T00:00:00Z",
        "finished_at": "2026-01-06T00:00:00Z",
        "events": [
            {
                "id": str(uuid.uuid4()),
                "cell_code": cell.cell_code,
                "event_type": "congestion",
                "severity": 0.5,
                "started_at": "2026-01-05T10:00:00Z",
                "ended_at": "2026-01-05T11:00:00Z",
            }
            for _ in range(1000)
        ],
    }
    with SessionLocal.begin() as session:
        session.execute(delete(SimulationRun).where(SimulationRun.id == run_id))
        session.execute(delete(Cell).where(Cell.id == cell.id))
        session.execute(delete(Region).where(Region.id == region.id))


def post_together(payloads: list[dict]) -> list[int]:
    barrier = Barrier(len(payloads))

    def post(body: dict) -> int:
        with TestClient(app, raise_server_exceptions=False) as client:
            barrier.wait()
            return client.post(URL, json=body).status_code

    with ThreadPoolExecutor(len(payloads)) as pool:
        return sorted(pool.map(post, payloads))


def count_events(payload: dict) -> int:
    query = select(func.count()).where(SimulationEvent.simulation_run_id == uuid.UUID(payload["id"]))
    with SessionLocal() as session:
        return session.scalar(query)


def test_simultaneous_identical_posts_create_only_one(payload):
    assert post_together([payload, payload]) == [200, 201]
    assert count_events(payload) == 1000


def test_simultaneous_different_posts_conflict(payload):
    assert post_together([payload, {**payload, "scenario": "outro"}]) == [201, 409]
    assert count_events(payload) == 1000

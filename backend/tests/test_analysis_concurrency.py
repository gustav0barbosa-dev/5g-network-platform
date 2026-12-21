"""Dois registros simultaneos da mesma analise, com conexoes e commits reais."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from analysis_payload import analysis, anomaly, simulation
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from app.infrastructure.database.session import SessionLocal
from app.main import app
from app.modules.analyses.models import AnalysisRun, Anomaly, ModelVersion
from app.modules.cells.models import Cell, CellStatus, Technology
from app.modules.incidents.models import Incident
from app.modules.regions.models import Region
from app.modules.simulations.models import SimulationRun

URL = "/api/v1/analyses"


@pytest.fixture
def payload(migrated_database, as_operator):
    suffix = uuid.uuid4().hex[:8].upper()
    code = f"CELL-{suffix}"
    with SessionLocal.begin() as session:
        region = Region(name=f"Concorrência {suffix}", state="SP")
        cell = Cell(
            cell_code=code,
            region=region,
            technology=Technology.FIVE_G,
            status=CellStatus.ONLINE,
            latitude=0,
            longitude=0,
        )
        session.add(cell)
    run = simulation([code])
    with TestClient(app) as client:
        assert client.post("/api/v1/simulations", json=run).status_code == 201
    anomalies = [anomaly(code, 10 * n, 10 * n + 8, "congestion", "congestion") for n in range(0, 140, 2)]
    body = analysis(run["id"], anomalies)
    body["model_version"] = body["model_version"] | {"artifact_sha256": uuid.uuid4().hex * 2}
    yield body
    with SessionLocal.begin() as session:
        session.execute(delete(AnalysisRun).where(AnalysisRun.id == uuid.UUID(body["id"])))
        session.execute(
            delete(ModelVersion).where(
                ModelVersion.artifact_sha256 == body["model_version"]["artifact_sha256"]
            )
        )
        session.execute(delete(SimulationRun).where(SimulationRun.id == uuid.UUID(run["id"])))
        session.execute(delete(Cell).where(Cell.id == cell.id))
        session.execute(delete(Region).where(Region.id == region.id))


def post_together(bodies: list[dict]) -> list[int]:
    barrier = Barrier(len(bodies))

    def post(body: dict) -> int:
        with TestClient(app, raise_server_exceptions=False) as client:
            barrier.wait()
            return client.post(URL, json=body).status_code

    with ThreadPoolExecutor(len(bodies)) as pool:
        return sorted(pool.map(post, bodies))


def stored(body: dict) -> tuple[int, int]:
    run_id = uuid.UUID(body["id"])
    with SessionLocal() as session:
        anomalies = session.scalar(select(func.count()).where(Anomaly.analysis_run_id == run_id))
        incidents = session.scalar(select(func.count()).where(Incident.analysis_run_id == run_id))
    return anomalies, incidents


def test_simultaneous_identical_posts_create_only_one(payload):
    assert post_together([payload, payload]) == [200, 201]
    assert stored(payload) == (70, 1)


def test_simultaneous_different_posts_conflict(payload):
    other = payload | {"new_network": True}
    assert post_together([payload, other]) == [201, 409]
    assert stored(payload)[0] == 70


def patch_together(url: str, bodies: list[dict]) -> list[int]:
    barrier = Barrier(len(bodies))

    def patch(body: dict) -> int:
        with TestClient(app, raise_server_exceptions=False) as client:
            barrier.wait()
            return client.patch(url, json=body).status_code

    with ThreadPoolExecutor(len(bodies)) as pool:
        return sorted(pool.map(patch, bodies))


@pytest.mark.parametrize("targets", [("ACKNOWLEDGED", "ACKNOWLEDGED"), ("RESOLVED", "DISMISSED")])
def test_simultaneous_status_changes_one_wins(payload, targets):
    with TestClient(app) as client:
        assert client.post(URL, json=payload).status_code == 201
        (incident,) = client.get("/api/v1/incidents", params={"analysis_run_id": payload["id"]}).json()
        url = f"/api/v1/incidents/{incident['id']}/status"
        assert patch_together(url, [{"status": target} for target in targets]) == [200, 409]
        detail = client.get(f"/api/v1/incidents/{incident['id']}").json()
    operator = [event for event in detail["events"] if event["actor"] == "operator"]
    assert len(operator) == 1 and operator[0]["to_status"] == detail["status"]

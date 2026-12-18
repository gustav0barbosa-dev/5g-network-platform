import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.modules.metrics.models import NetworkMetric
from app.modules.simulations.models import SimulationRun

URL = "/api/v1/metrics"
START = datetime(2026, 12, 16, 10, tzinfo=UTC)


@pytest.fixture
def cells(client, cell_payload) -> list[str]:
    return [
        client.post("/api/v1/cells", json={**cell_payload, "cell_code": code}).json()["id"]
        for code in ("CELL-001", "CELL-002")
    ]


@pytest.fixture
def cell_id(session, cells) -> str:
    """Primeira celula com medicoes nos minutos 0 a 4, gravadas fora de ordem; a segunda, com uma."""
    for owner, minute in [(0, 3), (0, 0), (0, 4), (0, 1), (0, 2), (1, 2)]:
        session.add(
            NetworkMetric(
                event_id=uuid.uuid4(),
                cell_id=uuid.UUID(cells[owner]),
                timestamp=START + timedelta(minutes=minute),
                source="batch",
                schema_version="1.0",
                availability=0,
            )
        )
    session.commit()
    return cells[0]


@pytest.fixture
def minutes(client, cell_id):
    def get(**params) -> list[int]:
        response = client.get(URL, params={"cell_id": cell_id, **params})
        assert response.status_code == 200, response.text
        assert {item["cell_id"] for item in response.json()} <= {cell_id}
        return [datetime.fromisoformat(item["timestamp"]).minute for item in response.json()]

    return get


def test_returns_only_the_cell_in_ascending_order(minutes):
    assert minutes() == [0, 1, 2, 3, 4]


def test_start_is_inclusive_and_end_is_exclusive(minutes):
    assert minutes(start="2026-12-16T10:01:00Z", end="2026-12-16T10:03:00Z") == [1, 2]
    assert minutes(start="2026-12-16T10:03:00Z") == [3, 4]
    assert minutes(end="2026-12-16T10:01:00Z") == [0]
    assert minutes(start="2026-12-16T07:03:00-03:00") == [3, 4]
    assert minutes(start="2027-01-01T00:00:00Z") == []


def test_pagination(minutes):
    assert minutes(limit=2) == [0, 1]
    assert minutes(limit=2, offset=3) == [3, 4]


def test_response_fields(client, cell_id):
    item = client.get(URL, params={"cell_id": cell_id, "limit": 1}).json()[0]
    assert item["timestamp"] == "2026-12-16T10:00:00Z"
    assert (item["availability"], item["rsrp"], item["source"]) == (0, None, "batch")


@pytest.mark.parametrize(
    "params",
    [
        {"start": "2026-12-16T10:00:00"},
        {"end": "2026-12-16T10:00:00"},
        {"start": "2026-12-16T10:00:00Z", "end": "2026-12-16T10:00:00Z"},
        {"start": "2026-12-16T11:00:00Z", "end": "2026-12-16T10:00:00Z"},
        {"start": "2026-12-16T08:00:00-03:00", "end": "2026-12-16T10:30:00Z"},
        {"limit": 0},
        {"limit": 1001},
        {"offset": -1},
    ],
)
def test_invalid_parameters(client, cell_id, params):
    response = client.get(URL, params={"cell_id": cell_id, **params})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


@pytest.fixture
def runs(session, cells) -> list[str]:
    """Duas simulacoes com as mesmas celulas e instantes, alem de uma medicao sem simulacao."""
    simulations = [SimulationRun(scenario=name, parameters={}, started_at=START) for name in ("a", "b")]
    session.add_all(simulations)
    session.flush()
    for run_id in (simulations[0].id, simulations[1].id, None):
        for cell in cells:
            for minute in range(3 if run_id else 1):
                session.add(
                    NetworkMetric(
                        event_id=uuid.uuid4(),
                        cell_id=uuid.UUID(cell),
                        timestamp=START + timedelta(minutes=minute),
                        source="simulator" if run_id else "batch",
                        schema_version="1.0",
                        simulation_run_id=run_id,
                        availability=0,
                    )
                )
    session.commit()
    return [str(run.id) for run in simulations]


def test_filter_by_simulation(client, cells, runs):
    def get(**params) -> list[tuple]:
        response = client.get(URL, params={"cell_id": cells[0], **params})
        assert response.status_code == 200, response.text
        return [(item["timestamp"][14:16], item["simulation_run_id"]) for item in response.json()]

    for run in runs:
        assert get(simulation_run_id=run) == [("00", run), ("01", run), ("02", run)]
    assert get(simulation_run_id=runs[0], start="2026-12-16T10:01:00Z", limit=1) == [("01", runs[0])]
    assert get(simulation_run_id=runs[0], limit=1, offset=2) == [("02", runs[0])]

    # Sem o filtro, continuam vindo todas as origens.
    everything = get()
    assert len(everything) == 7
    assert {run for _, run in everything} == {*runs, None}


def test_simulation_without_metrics_for_the_cell_is_empty(client, cells, session):
    run = SimulationRun(scenario="vazia", parameters={}, started_at=START)
    session.add(run)
    session.commit()
    response = client.get(URL, params={"cell_id": cells[0], "simulation_run_id": str(run.id)})
    assert (response.status_code, response.json()) == (200, [])


def test_unknown_or_invalid_simulation(client, cells):
    response = client.get(URL, params={"cell_id": cells[0], "simulation_run_id": str(uuid.uuid4())})
    assert response.status_code == 404
    assert "Simulação" in response.json()["error"]["message"]
    assert client.get(URL, params={"cell_id": cells[0], "simulation_run_id": "x"}).status_code == 422


def test_cell_is_required(client):
    assert client.get(URL).status_code == 422


def test_default_and_maximum_limit(client):
    parameters = client.get("/openapi.json").json()["paths"][URL]["get"]["parameters"]
    limit = next(item["schema"] for item in parameters if item["name"] == "limit")
    assert (limit["default"], limit["maximum"]) == (100, 1000)


def test_unknown_cell_is_404(client):
    response = client.get(URL, params={"cell_id": str(uuid.uuid4())})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"

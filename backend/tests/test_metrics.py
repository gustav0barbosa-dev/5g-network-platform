import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.modules.metrics.models import NetworkMetric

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

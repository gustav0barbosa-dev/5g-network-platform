"""Cobre, endpoint a endpoint, o que o CellController do network-service (Java) oferecia."""

import uuid
from datetime import UTC, datetime

import pytest

from app.modules.metrics.models import NetworkMetric

URL = "/api/v1/cells"


@pytest.fixture
def cell(client, cell_payload):
    response = client.post(URL, json=cell_payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_create_returns_cell_with_region(cell, cell_payload, region):
    expected = {**cell_payload, "region": region}
    del expected["region_id"]
    assert {key: cell[key] for key in expected} == expected
    assert cell["created_at"].endswith("Z")


def test_get_by_id_and_by_code(client, cell):
    assert client.get(f"{URL}/{cell['id']}").json() == cell
    assert client.get(f"{URL}/by-code/CELL-001").json() == cell


def test_list_filters_and_pagination(client, cell, cell_payload):
    other = client.post("/api/v1/regions", json={"name": "Centro", "state": "SP"}).json()
    client.post(
        URL, json={**cell_payload, "cell_code": "CELL-002", "region_id": other["id"], "status": "OFFLINE"}
    )

    def codes(**params):
        return [item["cell_code"] for item in client.get(URL, params=params).json()]

    assert codes() == ["CELL-001", "CELL-002"]
    assert codes(region_id=other["id"]) == ["CELL-002"]
    assert codes(status="ONLINE") == ["CELL-001"]
    assert codes(limit=1, offset=1) == ["CELL-002"]


def test_stats(client, cell, cell_payload):
    client.post(URL, json={**cell_payload, "cell_code": "CELL-002", "status": "CRITICAL"})
    assert client.get(f"{URL}/stats").json() == {
        "total": 2,
        "online": 1,
        "attention": 0,
        "critical": 1,
        "offline": 0,
    }


def test_replace(client, cell, cell_payload):
    other = client.post("/api/v1/regions", json={"name": "Centro", "state": "SP"}).json()
    payload = {**cell_payload, "region_id": other["id"], "band": None, "max_capacity": 500}
    response = client.put(f"{URL}/{cell['id']}", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert (body["region"], body["band"], body["max_capacity"]) == (other, None, 500)


def test_update_status(client, cell):
    response = client.patch(f"{URL}/{cell['id']}/status", json={"status": "ATTENTION"})
    assert response.status_code == 200
    assert response.json()["status"] == "ATTENTION"


def test_update_status_rejects_unknown_value(client, cell):
    # O servico Java gravava qualquer texto aqui.
    assert client.patch(f"{URL}/{cell['id']}/status", json={"status": "BANANA"}).status_code == 422


def test_delete(client, cell):
    assert client.delete(f"{URL}/{cell['id']}").status_code == 204
    assert client.get(f"{URL}/{cell['id']}").status_code == 404


def test_delete_cell_with_metrics_is_conflict(client, cell, session):
    metric = NetworkMetric(
        event_id=uuid.uuid4(),
        cell_id=uuid.UUID(cell["id"]),
        timestamp=datetime(2026, 12, 16, tzinfo=UTC),
        source="batch",
        schema_version="1.0",
        availability=0,
    )
    session.add(metric)
    session.commit()

    response = client.delete(f"{URL}/{cell['id']}")
    assert response.status_code == 409
    assert response.json()["error"] == {
        "code": "conflict",
        "message": "Célula CELL-001 tem métricas, eventos de simulação, anomalias ou incidentes "
        "e não pode ser excluída",
        "details": [],
    }
    assert client.get(f"{URL}/{cell['id']}").status_code == 200


def test_duplicate_code_is_conflict_on_create_and_replace(client, cell, cell_payload):
    # O servico Java respondia 500 no POST e aceitava a duplicidade no PUT.
    assert client.post(URL, json=cell_payload).status_code == 409
    second = client.post(URL, json={**cell_payload, "cell_code": "CELL-002"}).json()
    assert client.put(f"{URL}/{second['id']}", json=cell_payload).status_code == 409
    assert client.get(f"{URL}/{second['id']}").json()["cell_code"] == "CELL-002"


def test_unknown_region_is_404(client, cell_payload):
    response = client.post(URL, json={**cell_payload, "region_id": str(uuid.uuid4())})
    assert response.status_code == 404
    assert "Região" in response.json()["error"]["message"]


@pytest.mark.parametrize("method", ["get", "put", "patch", "delete"])
def test_unknown_cell_is_404(client, cell_payload, method):
    url = f"{URL}/{uuid.uuid4()}"
    calls = {
        "get": lambda: client.get(url),
        "put": lambda: client.put(url, json=cell_payload),
        "patch": lambda: client.patch(f"{url}/status", json={"status": "ONLINE"}),
        "delete": lambda: client.delete(url),
    }
    assert calls[method]().status_code == 404


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("cell_code", "cell 1"),
        ("cell_code", "AB"),
        ("technology", "3G"),
        ("status", "UNKNOWN"),
        ("latitude", -91),
        ("longitude", 181),
        ("max_capacity", -1),
        ("max_capacity", 2**31),
        ("band", "x" * 11),
    ],
)
def test_invalid_fields(client, cell_payload, field, value):
    response = client.post(URL, json={**cell_payload, field: value})
    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["field"] == f"body.{field}"


def test_unexpected_error_does_not_leak_details(client, monkeypatch):
    def explode(*_args, **_kwargs):
        raise RuntimeError("senha do banco")

    monkeypatch.setattr("app.modules.cells.service.get_stats", explode)
    response = client.get(f"{URL}/stats")
    assert response.status_code == 500
    assert "senha" not in response.text
    assert response.json()["error"]["code"] == "internal_error"

import uuid

import pytest


def test_create_list_and_get(client, region):
    assert client.get("/api/v1/regions").json() == [region]
    assert client.get(f"/api/v1/regions/{region['id']}").json() == region


def test_duplicate_is_conflict(client, region):
    response = client.post("/api/v1/regions", json={"name": "Zona Sul", "state": "SP"})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"


def test_same_name_in_another_state_is_allowed(client, region):
    assert client.post("/api/v1/regions", json={"name": "Zona Sul", "state": "RJ"}).status_code == 201


def test_unknown_region_is_404(client):
    assert client.get(f"/api/v1/regions/{uuid.uuid4()}").status_code == 404


@pytest.mark.parametrize("payload", [{"name": "  ", "state": "SP"}, {"name": "Centro", "state": "sp"}, {}])
def test_invalid_payload(client, payload):
    assert client.post("/api/v1/regions", json=payload).status_code == 422

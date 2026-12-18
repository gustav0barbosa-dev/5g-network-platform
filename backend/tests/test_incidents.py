import itertools

import pytest
from analysis_payload import analysis, anomaly, simulation
from sqlalchemy import event

from app.infrastructure.database.session import engine

URL = "/api/v1/analyses"


@pytest.fixture
def network(client, region):
    codes = ["CELL-B01", "CELL-B02", "CELL-B03"]
    for code in codes:
        body = {"cell_code": code, "region_id": region["id"], "technology": "5G", "status": "ONLINE"}
        assert client.post("/api/v1/cells", json=body | {"latitude": 0, "longitude": 0}).status_code == 201
    run = simulation(codes)
    assert client.post("/api/v1/simulations", json=run).status_code == 201
    return run["id"], codes


@pytest.fixture
def registered(client, network):
    simulation_id, (first, second, third) = network
    body = analysis(
        simulation_id,
        [
            anomaly(first, 60, 90, "congestion", "congestion", level=0.8),
            anomaly(first, 100, 130, "congestion", "congestion", level=0.6),
            anomaly(second, 60, 90, "interference", "normal_variation", level=0.4),
            anomaly(second, 300, 330, "outage", "outage", rule="outage", level=0.2),
            anomaly(third, 400, 420, "backhaul_degradation", level=0.3),
        ],
    )
    assert client.post(URL, json=body).status_code == 201
    return body


def incidents(client, body, **params):
    response = client.get("/api/v1/incidents", params={"analysis_run_id": body["id"], **params})
    assert response.status_code == 200, response.text
    return response.json()


def test_analysis_totals(client, registered):
    listed = client.get(URL).json()
    assert [item["id"] for item in listed] == [registered["id"]]
    detail = client.get(f"{URL}/{registered['id']}").json()
    assert detail == listed[0]
    assert detail["anomalies"] == 5 and detail["incidents"] == 4
    assert detail["by_classification"] == {
        "congestion": 2,
        "interference": 0,
        "backhaul_degradation": 1,
        "normal_variation": 1,
        "outage": 1,
    }
    assert sum(detail["by_severity"].values()) == 5
    assert client.get(f"{URL}/00000000-0000-0000-0000-000000000000").status_code == 404


def test_anomaly_filters_and_detail(client, registered):
    url = "/api/v1/anomalies"
    params = {"analysis_run_id": registered["id"]}
    everything = client.get(url, params=params).json()
    assert len(everything) == 5
    assert [item["started_at"] for item in everything] == sorted(item["started_at"] for item in everything)
    assert len(client.get(url, params=params | {"classification": "congestion"}).json()) == 2
    assert len(client.get(url, params=params | {"classification": "normal_variation"}).json()) == 1
    assert len(client.get(url, params=params | {"min_score": 60}).json()) == 2
    first_cell = everything[0]["cell_id"]
    assert all(
        item["cell_id"] == first_cell
        for item in client.get(url, params=params | {"cell_id": first_cell}).json()
    )
    window = {"start": "2026-01-05T04:00:00Z", "end": "2026-01-05T06:00:00Z"}
    assert [item["rule"] for item in client.get(url, params=params | window).json()] == ["outage"]
    assert client.get(url).status_code == 422  # analysis_run_id obrigatorio
    assert client.get(url, params=params | {"limit": 2, "offset": 4}).json()[0]["id"] == everything[4]["id"]

    detail = client.get(f"{url}/{everything[0]['id']}").json()
    assert [item["stage"] for item in detail["assessments"]] == ["confirmation", "final"]
    assert {"deviation", "affected_indicators", "persistence", "user_impact", "spread"} <= set(
        detail["assessments"][0]
    )
    assert detail["explanations"][0]["summary"].startswith("Latência")
    assert detail["incident_id"]


def test_min_score_uses_the_latest_assessment(client, registered):
    params = {"analysis_run_id": registered["id"], "min_score": 60}
    scores = [item["score"] for item in client.get("/api/v1/anomalies", params=params).json()]
    assert scores and min(scores) >= 60


def test_incident_list_filters_and_order(client, registered, region):
    found = incidents(client, registered)
    assert [item["risk_score"] for item in found] == sorted(
        (item["risk_score"] for item in found), reverse=True
    )
    assert {item["status"] for item in found} == {"OPEN", "DISMISSED"}
    assert len(incidents(client, registered, status="DISMISSED")) == 1
    assert all(item["severity"] == "HIGH" for item in incidents(client, registered, severity="HIGH"))
    cell = found[0]["cell_id"]
    assert {item["cell_id"] for item in incidents(client, registered, cell_id=cell)} == {cell}
    assert len(incidents(client, registered, region_id=region["id"])) == len(found)
    assert incidents(client, registered, region_id="00000000-0000-0000-0000-000000000000") == []
    assert client.get("/api/v1/incidents").status_code == 422


def test_incident_detail_has_anomalies_and_history(client, registered):
    congestion = next(
        item for item in incidents(client, registered) if item["classification"] == "congestion"
    )
    detail = client.get(f"/api/v1/incidents/{congestion['id']}").json()
    assert len(detail["anomalies"]) == 2
    sequences = [item["sequence"] for item in detail["events"]]
    assert sequences == list(range(1, len(sequences) + 1))
    assert detail["events"][0]["event_type"] == "opened"
    assert {item["actor"] for item in detail["events"]} == {"system"}
    assert "anomaly_added" in {item["event_type"] for item in detail["events"]}


VALID = {("OPEN", "ACKNOWLEDGED"), ("OPEN", "RESOLVED"), ("OPEN", "DISMISSED"),
         ("ACKNOWLEDGED", "RESOLVED"), ("ACKNOWLEDGED", "DISMISSED")}  # fmt: skip
STATUSES = ("OPEN", "ACKNOWLEDGED", "RESOLVED", "DISMISSED")
PATHS = {"OPEN": [], "ACKNOWLEDGED": ["ACKNOWLEDGED"], "RESOLVED": ["RESOLVED"], "DISMISSED": ["DISMISSED"]}


@pytest.mark.parametrize(("current", "target"), list(itertools.product(STATUSES, STATUSES)))
def test_every_transition(client, registered, current, target):
    incident = next(item for item in incidents(client, registered, status="OPEN"))
    url = f"/api/v1/incidents/{incident['id']}/status"
    for step in PATHS[current]:
        assert client.patch(url, json={"status": step}).status_code == 200
    response = client.patch(url, json={"status": target, "note": "verificado em campo"})
    if (current, target) in VALID:
        assert response.status_code == 200, response.text
        detail = response.json()
        assert detail["status"] == target
        last = detail["events"][-1]
        assert (last["from_status"], last["to_status"], last["actor"]) == (current, target, "operator")
        assert last["note"] == "verificado em campo"
        assert (detail["closed_at"] is not None) == (target in ("RESOLVED", "DISMISSED"))
    else:
        assert response.status_code == 409
        assert "Transição inválida" in response.json()["error"]["message"]


def test_patch_unknown_incident_and_bad_body(client):
    url = "/api/v1/incidents/00000000-0000-0000-0000-000000000000/status"
    assert client.patch(url, json={"status": "ACKNOWLEDGED"}).status_code == 404
    assert client.patch(url, json={"status": "CLOSED"}).status_code == 422


def test_identical_resend_preserves_operator_changes(client, registered):
    incident = incidents(client, registered, status="OPEN")[0]
    url = f"/api/v1/incidents/{incident['id']}/status"
    acknowledged = client.patch(url, json={"status": "ACKNOWLEDGED"}).json()
    assert client.post(URL, json=registered).status_code == 200
    after = client.get(f"/api/v1/incidents/{incident['id']}").json()
    assert after["status"] == "ACKNOWLEDGED"
    assert after["events"] == acknowledged["events"]
    assert len(incidents(client, registered)) == 4


def count_queries(action) -> int:
    statements = []

    def listener(*args):
        statements.append(args[2])

    event.listen(engine, "before_cursor_execute", listener)
    try:
        action()
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    return len(statements)


def test_lists_do_not_query_per_item(client, network):
    simulation_id, codes = network
    small = analysis(simulation_id, [anomaly(codes[0], 60, 90, "congestion", "congestion")])
    big = analysis(
        simulation_id,
        [anomaly(codes[n % 3], 100 * n, 100 * n + 30, "congestion", "congestion") for n in range(12)],
    )
    big["model_version"] = big["model_version"] | {"artifact_sha256": "c" * 64}
    for body in (small, big):
        assert client.post(URL, json=body).status_code == 201
    for path in ("/api/v1/anomalies", "/api/v1/incidents"):
        few = count_queries(lambda p=path: client.get(p, params={"analysis_run_id": small["id"]}))
        many = count_queries(lambda p=path: client.get(p, params={"analysis_run_id": big["id"]}))
        assert few == many, path
    assert count_queries(lambda: client.get(URL, params={"limit": 1})) == count_queries(
        lambda: client.get(URL)
    )

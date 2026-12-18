import copy
import json
import uuid
from pathlib import Path

import pytest
from analysis_payload import analysis, anomaly, components, simulation
from sqlalchemy import func, select

from app.modules.analyses import risk_policy
from app.modules.analyses.models import AnalysisRun, Anomaly, Explanation, ModelVersion, RiskAssessment
from app.modules.incidents.models import Incident, IncidentAnomaly, IncidentEvent

URL = "/api/v1/analyses"
EXAMPLES = Path(__file__).parents[2] / "docs" / "ml" / "risk_policy_examples.json"
TABLES = (
    ModelVersion,
    AnalysisRun,
    Anomaly,
    RiskAssessment,
    Explanation,
    Incident,
    IncidentAnomaly,
    IncidentEvent,
)


@pytest.fixture
def network(client, region):
    codes = ["CELL-A01", "CELL-A02"]
    for code in codes:
        body = {"cell_code": code, "region_id": region["id"], "technology": "5G", "status": "ONLINE"}
        assert client.post("/api/v1/cells", json=body | {"latitude": 0, "longitude": 0}).status_code == 201
    run = simulation(codes)
    assert client.post("/api/v1/simulations", json=run).status_code == 201
    return run["id"], codes


@pytest.fixture
def payload(network):
    simulation_id, (first, second) = network
    return analysis(
        simulation_id,
        [
            anomaly(first, 60, 90, "congestion", "congestion"),
            anomaly(first, 120, 150, "congestion", "congestion"),
            anomaly(second, 60, 90, "interference", "normal_variation"),
            anomaly(second, 300, 330, "outage", "outage", rule="outage"),
        ],
    )


def counts(session) -> dict[str, int]:
    return {table.__tablename__: session.scalar(select(func.count()).select_from(table)) for table in TABLES}


def test_shared_risk_examples():
    content = json.loads(EXAMPLES.read_text(encoding="utf-8"))
    version = content["policy_version"]
    for example in content["examples"]:
        score = risk_policy.risk_score(version, example["components"], outage=example["rule"] == "outage")
        assert score == pytest.approx(example["score"], abs=content["tolerance"]), example["name"]
        assert risk_policy.severity(version, example["score"]) == example["severity"], example["name"]


def test_register_creates_everything(client, session, payload):
    response = client.post(URL, json=payload)
    assert response.status_code == 201
    assert response.json() == {"id": payload["id"]}
    stored = counts(session)
    assert stored["anomalies"] == 4
    assert stored["risk_assessments"] == 8
    assert stored["explanations"] == 4
    # CELL-A01: duas congestoes a 30 min uma da outra, um incidente. CELL-A02: um descartado e um outage.
    assert stored["incidents"] == 3
    assert stored["incident_anomalies"] == 4


def test_identical_resend_is_200_and_changes_nothing(client, session, payload):
    assert client.post(URL, json=payload).status_code == 201
    before = counts(session)
    assert client.post(URL, json=payload).status_code == 200
    assert counts(session) == before


def test_same_id_with_other_content_is_409(client, session, payload):
    assert client.post(URL, json=payload).status_code == 201
    before = counts(session)
    changed = copy.deepcopy(payload)
    changed["anomalies"][0]["max_score"] = 9.9
    response = client.post(URL, json=changed)
    assert response.status_code == 409
    assert "conteúdo diferente" in response.json()["error"]["message"]
    assert counts(session) == before


def test_same_model_sha_with_other_content_is_409(client, session, payload):
    assert client.post(URL, json=payload).status_code == 201
    before = counts(session)
    other = analysis(payload["simulation_run_id"], []) | {
        "model_version": payload["model_version"] | {"version": "2.0.0"}
    }
    assert client.post(URL, json=other).status_code == 409
    assert counts(session) == before


@pytest.mark.parametrize("missing", ["cell", "simulation"])
def test_unknown_cell_or_simulation_is_404(client, session, payload, missing):
    before = counts(session)
    if missing == "cell":
        payload["anomalies"][0]["cell_code"] = "CELL-ZZZ"
    else:
        payload["simulation_run_id"] = "00000000-0000-0000-0000-00000000dead"
    response = client.post(URL, json=payload)
    assert response.status_code == 404
    assert counts(session) == before


def change(payload, path, value):
    target = payload
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return payload


INVALID = {
    "score que não corresponde aos componentes": (["anomalies", 0, "assessments", 0, "score"], 90.0),
    "severidade que não corresponde ao score": (["anomalies", 0, "assessments", 0, "severity"], "LOW"),
    "versão de política desconhecida": (["risk_policy_version"], "risk-v9"),
    "NaN": (["anomalies", 0, "max_score"], float("nan")),
    "infinito": (["anomalies", 0, "assessments", 0, "components", "deviation"], float("inf")),
    "data numérica": (["anomalies", 0, "started_at"], 1767571200),
    "data sem fuso": (["anomalies", 0, "started_at"], "2026-01-05T01:00:00"),
    "componente acima de 1": (["anomalies", 0, "assessments", 0, "components", "persistence"], 1.5),
    "final antes de confirmation": (["anomalies", 0, "assessments"], None),
    "outage com max_score": (["anomalies", 3, "max_score"], 2.0),
    "classe outage em detector": (["anomalies", 0, "assessments", 0, "classification"], "outage"),
    "fora do período": (["anomalies", 0, "started_at"], "2025-12-31T00:00:00Z"),
    "formato desconhecido": (["format"], 2),
}


@pytest.mark.parametrize("case", INVALID)
def test_inconsistent_data_is_422_and_writes_nothing(client, session, payload, case):
    path, value = INVALID[case]
    if case == "final antes de confirmation":
        value = list(reversed(payload["anomalies"][0]["assessments"]))
    body = json.dumps(change(payload, path, value), allow_nan=True)
    before = counts(session)
    response = client.post(URL, content=body, headers={"Content-Type": "application/json"})
    assert response.status_code == 422, response.text
    assert counts(session) == before


def test_score_tolerance_is_0_1(client, payload):
    item = payload["anomalies"][0]["assessments"][0]
    item["score"] = round(item["score"] + 0.09, 2)
    assert client.post(URL, json=payload).status_code == 201


def test_null_spread_redistributes_weights(client, payload):
    first = payload["anomalies"][0]
    for item in first["assessments"]:
        item["components"] = components(0.5, spread=None) | {"deviation": 0.2}
        item["score"] = round(risk_policy.risk_score("risk-v1", item["components"], outage=False), 2)
        item["severity"] = risk_policy.severity("risk-v1", item["score"]).value
    assert client.post(URL, json=payload).status_code == 201


def test_at_most_10000_anomalies(client, payload):
    payload["anomalies"] = [payload["anomalies"][0]] * 10_001
    response = client.post(URL, json=payload)
    assert response.status_code == 422


def test_repeated_anomaly_ids_are_422(client, payload):
    payload["anomalies"][1]["id"] = payload["anomalies"][0]["id"]
    assert client.post(URL, json=payload).status_code == 422


def test_delete_cell_with_anomalies_is_409(client, payload):
    assert client.post(URL, json=payload).status_code == 201
    cell = client.get(f"/api/v1/cells/by-code/{payload['anomalies'][0]['cell_code']}").json()
    response = client.delete(f"/api/v1/cells/{cell['id']}")
    assert response.status_code == 409
    assert "anomalias ou incidentes" in response.json()["error"]["message"]


def test_another_model_creates_another_set_of_incidents(client, session, payload):
    assert client.post(URL, json=payload).status_code == 201
    other = copy.deepcopy(payload)
    other["id"] = "11111111-1111-1111-1111-111111111111"
    other["model_version"] = payload["model_version"] | {"artifact_sha256": "b" * 64}
    for item in other["anomalies"]:
        item["id"] = str(uuid.uuid4())
    assert client.post(URL, json=other).status_code == 201
    assert counts(session)["incidents"] == 6
    runs = session.execute(
        select(Incident.analysis_run_id, func.count()).group_by(Incident.analysis_run_id)
    ).all()
    assert sorted(total for _, total in runs) == [3, 3]

import uuid

import pytest
from analysis_payload import analysis, simulation
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from app.modules.analyses.models import ModelStatus, ModelVersion

URL = "/api/v1/model-versions"


def model(**changes) -> dict:
    return {
        "name": "network-intelligence-operational",
        "version": "1.0.0",
        "artifact_sha256": uuid.uuid4().hex * 2,
        "details": {"detector": "lof", "classifier": "xgboost"},
        "training_dataset_sha256": "b" * 64,
        "training_simulation_run_id": str(uuid.uuid4()),
        "validation": {"detector": {"name": "lof", "f1": 0.75}, "classifier": {"macro_f1": {"final": 0.8}}},
        "risk_policy_version": "risk-v1",
        **changes,
    }


def register(client, body: dict) -> str:
    response = client.post(URL, json=body)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def promote(client, model_id: str, note: str | None = None):
    return client.post(f"{URL}/{model_id}/promote", json={"note": note} if note else {})


def test_register_creates_candidate_with_history(client):
    body = model()
    model_id = register(client, body)
    detail = client.get(f"{URL}/{model_id}").json()
    assert detail["status"] == "candidate"
    assert detail["training_dataset_sha256"] == body["training_dataset_sha256"]
    assert detail["validation"] == body["validation"]
    assert detail["risk_policy_version"] == "risk-v1"
    assert detail["registered_at"] is not None
    (event,) = detail["events"]
    assert (event["event_type"], event["from_status"], event["to_status"]) == (
        "registered",
        None,
        "candidate",
    )
    assert event["username"] == "operadora"


def test_register_again_is_idempotent_and_different_content_conflicts(client):
    body = model()
    model_id = register(client, body)
    again = client.post(URL, json=body)
    assert again.status_code == 200 and again.json()["id"] == model_id
    changed = client.post(URL, json=body | {"validation": {"detector": {"f1": 0.1}}})
    assert changed.status_code == 409
    other_identity = client.post(URL, json=body | {"details": {"detector": "iforest"}})
    assert other_identity.status_code == 409
    assert len(client.get(f"{URL}/{model_id}").json()["events"]) == 1


def test_register_refuses_unknown_risk_policy_and_bad_hash(client):
    assert client.post(URL, json=model(risk_policy_version="risk-v9")).status_code == 422
    assert client.post(URL, json=model(training_dataset_sha256="xyz")).status_code == 422
    assert client.post(URL, json=model(extra=1)).status_code == 422


def test_version_created_by_an_analysis_is_registered_later(client):
    run = simulation([])
    assert client.post("/api/v1/simulations", json=run).status_code == 201
    body = analysis(run["id"], [])
    assert client.post("/api/v1/analyses", json=body).status_code == 201
    created = client.get(f"/api/v1/analyses/{body['id']}").json()["model_version"]
    stored = client.get(f"{URL}/{created['id']}").json()
    assert stored["status"] == "candidate" and stored["registered_at"] is None
    assert promote(client, created["id"]).status_code == 409

    identity = {key: body["model_version"][key] for key in ("name", "version", "artifact_sha256", "details")}
    assert register(client, model(**identity)) == created["id"]
    assert promote(client, created["id"]).status_code == 200


def test_promotion_keeps_one_active_and_records_who_and_why(client):
    assert client.get(f"{URL}/active").status_code == 404
    first, second = register(client, model()), register(client, model(version="1.1.0"))

    response = promote(client, first, "primeira versão")
    assert response.status_code == 200 and response.json()["status"] == "active"
    assert client.get(f"{URL}/active").json()["id"] == first

    detail = promote(client, second, "melhor F1 na validação").json()
    assert detail["status"] == "active"
    promoted = detail["events"][-1]
    assert promoted["event_type"] == "promoted" and promoted["from_status"] == "candidate"
    assert promoted["details"] == {"replaced": first}
    assert promoted["note"] == "melhor F1 na validação" and promoted["username"] == "operadora"

    old = client.get(f"{URL}/{first}").json()
    assert old["status"] == "retired"
    assert old["events"][-1]["details"] == {"replaced_by": second}
    assert [m["id"] for m in client.get(URL, params={"status": "active"}).json()] == [second]


def test_retired_version_can_return_and_history_is_ordered(client):
    first, second = register(client, model()), register(client, model(version="1.1.0"))
    for target in (first, second, first):
        assert promote(client, target).status_code == 200
    assert client.get(f"{URL}/active").json()["id"] == first
    events = client.get(f"{URL}/{first}").json()["events"]
    assert [(e["event_type"], e["to_status"]) for e in events] == [
        ("registered", "candidate"),
        ("promoted", "active"),
        ("retired", "retired"),
        ("promoted", "active"),
    ]
    assert [e["sequence"] for e in events] == [1, 2, 3, 4]
    history = client.get(f"{URL}/history", params={"limit": 2}).json()
    # A mesma promocao: a ativacao vem antes da aposentadoria da versao que ela substituiu.
    assert [(h["model_version_id"], h["event_type"]) for h in history] == [
        (first, "promoted"),
        (second, "retired"),
    ]


def test_invalid_changes_conflict(client):
    candidate, active = register(client, model()), register(client, model(version="2.0.0"))
    assert promote(client, active).status_code == 200
    assert promote(client, active).status_code == 409
    assert client.post(f"{URL}/{active}/retire", json={}).status_code == 409

    retired = client.post(f"{URL}/{candidate}/retire", json={"note": "descartada"})
    assert retired.status_code == 200 and retired.json()["status"] == "retired"
    assert client.post(f"{URL}/{candidate}/retire", json={}).status_code == 409
    assert client.get(f"{URL}/active").json()["id"] == active

    missing = uuid.uuid4()
    assert promote(client, str(missing)).status_code == 404
    assert client.get(f"{URL}/{missing}").status_code == 404
    assert client.post(f"{URL}/{candidate}/promote", json={"note": ""}).status_code == 422


def test_database_refuses_two_active_versions(client, session):
    first, second = register(client, model()), register(client, model(version="1.1.0"))
    assert promote(client, first).status_code == 200
    with pytest.raises(IntegrityError):
        with session.begin_nested():
            session.execute(
                update(ModelVersion)
                .where(ModelVersion.id == uuid.UUID(second))
                .values(status=ModelStatus.ACTIVE)
            )


def test_database_refuses_active_version_without_registration(client, session):
    run = simulation([])
    assert client.post("/api/v1/simulations", json=run).status_code == 201
    body = analysis(run["id"], [])
    assert client.post("/api/v1/analyses", json=body).status_code == 201
    with pytest.raises(IntegrityError):
        with session.begin_nested():
            session.execute(
                update(ModelVersion)
                .where(ModelVersion.artifact_sha256 == body["model_version"]["artifact_sha256"])
                .values(status=ModelStatus.ACTIVE)
            )

import uuid

import pytest
from analysis_payload import analysis, simulation

EVALUATIONS = "/api/v1/model-evaluations"
DRIFT = "/api/v1/drift-reports"
STATS = "/api/v1/inference-stats"


@pytest.fixture
def analysis_run(client) -> dict:
    run = simulation([])
    assert client.post("/api/v1/simulations", json=run).status_code == 201
    body = analysis(run["id"], [])
    assert client.post("/api/v1/analyses", json=body).status_code == 201
    return client.get(f"/api/v1/analyses/{body['id']}").json()


def counts(scope="unseen", **changes) -> dict:
    return {
        "scope": scope,
        "period_start": "2026-01-05T03:00:00Z",
        "period_end": "2026-01-06T03:00:00Z",
        "cells": 10,
        "cell_days": 10.0,
        "events": 8,
        "events_detected": 6,
        "alerts": 12,
        "false_alerts": 3,
        "outage_only_alerts": 1,
        "median_delay_minutes": 10.0,
        **changes,
    }


def report(variable="latency_ms", metric="psi", value=0.05, threshold=0.2, kind="indicator") -> dict:
    return {
        "kind": kind,
        "variable": variable,
        "metric": metric,
        "reference_start": "2026-01-05T03:00:00Z",
        "reference_end": "2026-01-23T03:00:00Z",
        "current_start": "2026-02-09T03:00:00Z",
        "current_end": "2026-02-23T03:00:00Z",
        "value": value,
        "p_value": None if metric == "psi" else 0.001,
        "threshold": threshold,
        "alert": value >= threshold,
        "reference_count": 1000,
        "current_count": 4000,
    }


def stat(model_version: dict, **changes) -> dict:
    return {
        "id": str(uuid.uuid4()),
        "model_version": {
            key: model_version[key] for key in ("name", "version", "artifact_sha256", "details")
        },
        "window_start": "2026-12-22T10:00:00Z",
        "window_end": "2026-12-22T10:01:00Z",
        "inferences": 20,
        "measurements": 400,
        "total_seconds": 2.0,
        "max_seconds": 0.3,
        "p95_seconds": 0.2,
        **changes,
    }


def test_evaluations_are_replaced_and_rates_computed(client, analysis_run):
    body = {"analysis_run_id": analysis_run["id"], "evaluations": [counts("seen"), counts("unseen")]}
    response = client.put(EVALUATIONS, json=body)
    assert response.status_code == 200
    unseen = next(item for item in response.json() if item["scope"] == "unseen")
    assert unseen["model_version_id"] == analysis_run["model_version"]["id"]
    assert unseen["precision"] == pytest.approx(8 / 11)  # 12 alertas, 1 so de outage, 3 falsos
    assert unseen["recall"] == pytest.approx(6 / 8)
    p, r = 8 / 11, 6 / 8
    assert unseen["f1"] == pytest.approx(2 * p * r / (p + r))
    assert unseen["false_alerts_per_cell_day"] == pytest.approx(0.3)

    again = client.put(EVALUATIONS, json={**body, "evaluations": [counts("unseen", false_alerts=0)]})
    assert [item["scope"] for item in again.json()] == ["unseen"]
    listed = client.get(EVALUATIONS, params={"analysis_run_id": analysis_run["id"]}).json()
    assert len(listed) == 1 and listed[0]["precision"] == pytest.approx(1.0)


def test_rates_without_base_are_null(client, analysis_run):
    empty = counts(events=0, events_detected=0, alerts=0, false_alerts=0, outage_only_alerts=0)
    (item,) = client.put(
        EVALUATIONS, json={"analysis_run_id": analysis_run["id"], "evaluations": [empty]}
    ).json()
    assert (item["precision"], item["recall"], item["f1"]) == (None, None, None)


@pytest.mark.parametrize(
    "changes",
    [
        {"events_detected": 9},
        {"false_alerts": 12},
        {"period_end": "2026-01-05T03:00:00Z"},
        {"cell_days": 0},
        {"scope": "outro"},
    ],
)
def test_inconsistent_evaluations_are_refused(client, analysis_run, changes):
    body = {"analysis_run_id": analysis_run["id"], "evaluations": [counts(**changes)]}
    assert client.put(EVALUATIONS, json=body).status_code == 422


def test_evaluation_of_unknown_analysis_and_repeated_scope(client, analysis_run):
    assert (
        client.put(
            EVALUATIONS, json={"analysis_run_id": str(uuid.uuid4()), "evaluations": [counts()]}
        ).status_code
        == 404
    )
    twice = {"analysis_run_id": analysis_run["id"], "evaluations": [counts(), counts()]}
    assert client.put(EVALUATIONS, json=twice).status_code == 422


def test_inference_stats_are_idempotent(client, analysis_run):
    body = stat(analysis_run["model_version"])
    assert client.post(STATS, json=body).status_code == 201
    assert client.post(STATS, json=body).status_code == 200
    assert client.post(STATS, json=body | {"inferences": 21}).status_code == 409
    assert client.post(STATS, json=body | {"id": str(uuid.uuid4()), "p95_seconds": 0.5}).status_code == 422


def test_inference_of_an_unknown_version_creates_it_as_candidate(client):
    new = {
        "name": "network-intelligence-operational",
        "version": "1.2.0",
        "artifact_sha256": "c" * 64,
        "details": {},
    }
    assert client.post(STATS, json=stat(new)).status_code == 201
    (found,) = [m for m in client.get("/api/v1/model-versions").json() if m["artifact_sha256"] == "c" * 64]
    assert found["status"] == "candidate"


def test_performance_sums_counts_by_scope_with_latency_and_drift(client, analysis_run):
    model_id = analysis_run["model_version"]["id"]
    assert client.get(f"/api/v1/model-versions/{model_id}/performance").json() == {
        "model_version_id": model_id,
        "scopes": {},
        "latency": None,
        "drift": None,
    }
    run = simulation([])
    assert client.post("/api/v1/simulations", json=run).status_code == 201
    other = analysis(run["id"], [])
    assert client.post("/api/v1/analyses", json=other).status_code == 201
    for run_id, false in ((analysis_run["id"], 3), (other["id"], 5)):
        body = {"analysis_run_id": run_id, "evaluations": [counts(false_alerts=false)]}
        assert client.put(EVALUATIONS, json=body).status_code == 200
    for seconds in (0.2, 0.4):
        body = stat(
            analysis_run["model_version"], total_seconds=2.0, max_seconds=seconds, p95_seconds=seconds
        )
        assert client.post(STATS, json=body).status_code == 201
    reports = [report(), report("prb_utilization", value=0.4), report("prb_utilization", "ks", 0.3, 0.1)]
    assert client.put(DRIFT, json={"analysis_run_id": other["id"], "reports": reports}).status_code == 200

    result = client.get(f"/api/v1/model-versions/{model_id}/performance").json()
    unseen = result["scopes"]["unseen"]
    assert (unseen["analyses"], unseen["alerts"], unseen["false_alerts"], unseen["cell_days"]) == (
        2,
        24,
        8,
        20,
    )
    assert unseen["precision"] == pytest.approx((22 - 8) / 22)
    assert unseen["false_alerts_per_cell_day"] == pytest.approx(0.4)
    latency = result["latency"]
    assert (latency["windows"], latency["inferences"], latency["measurements"]) == (2, 40, 800)
    assert latency["mean_seconds"] == pytest.approx(0.1)
    assert latency["mean_ms_per_measurement"] == pytest.approx(5.0)
    assert (latency["max_seconds"], latency["worst_p95_seconds"]) == (0.4, 0.4)
    drift = result["drift"]
    assert drift["analysis_run_id"] == other["id"] and drift["alerts"] == 2
    assert drift["variables_with_alert"] == ["indicator:prb_utilization"]
    assert client.get(f"/api/v1/model-versions/{uuid.uuid4()}/performance").status_code == 404


def test_drift_reports_are_replaced_and_filtered(client, analysis_run):
    body = {"analysis_run_id": analysis_run["id"], "reports": [report(), report("sinr", value=0.3)]}
    saved = client.put(DRIFT, json=body).json()
    assert {item["variable"] for item in saved} == {"latency_ms", "sinr"}
    assert saved[0]["model_version_id"] == analysis_run["model_version"]["id"]
    flagged = client.get(DRIFT, params={"analysis_run_id": analysis_run["id"], "alert": True}).json()
    assert [item["variable"] for item in flagged] == ["sinr"]

    client.put(DRIFT, json={**body, "reports": [report("rsrp", kind="feature")]})
    assert [
        item["variable"] for item in client.get(DRIFT, params={"analysis_run_id": analysis_run["id"]}).json()
    ] == ["rsrp"]


@pytest.mark.parametrize(
    "changes",
    [
        {"alert": True},  # valor abaixo do limiar
        {"variable": "Latência"},
        {"current_end": "2026-02-09T03:00:00Z"},
        {"p_value": 1.5},
        {"value": -1},
    ],
)
def test_inconsistent_drift_reports_are_refused(client, analysis_run, changes):
    body = {"analysis_run_id": analysis_run["id"], "reports": [report() | changes]}
    assert client.put(DRIFT, json=body).status_code == 422


def test_reader_cannot_write_reports(client, analysis_run):
    from app.api.security import current_user
    from app.main import app
    from app.modules.users.models import Role, User

    app.dependency_overrides[current_user] = lambda: User(username="leitora", role=Role.READER)
    body = {"analysis_run_id": analysis_run["id"], "reports": [report()]}
    assert client.put(DRIFT, json=body).status_code == 403
    assert client.get(DRIFT).status_code == 200

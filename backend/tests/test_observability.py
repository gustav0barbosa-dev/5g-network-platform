"""Id de requisicao, logs em JSON, /metrics e sinais de vida dos processos de fundo."""

import json
import logging
import re

import pytest
from sqlalchemy import text
from test_model_monitoring import analysis_run, counts, report, stat  # noqa: F401
from test_model_versions import model as registration
from test_model_versions import promote, register

from app.core.logging import JsonFormatter, RequestIdFilter, request_id
from app.infrastructure.messaging import get_kafka_probe
from app.main import app

STARTED = "2026-12-22T10:00:00Z"


@pytest.fixture
def kafka_up():
    app.dependency_overrides[get_kafka_probe] = lambda: lambda: True
    yield


def sample(body: str, name: str, **labels: str) -> float | None:
    """O valor de uma serie no texto do Prometheus, ou None."""
    for line in body.splitlines():
        if not line.startswith(name + "{") and not line.startswith(name + " "):
            continue
        found = dict(re.findall(r'(\w+)="([^"]*)"', line.split(" ")[0]))
        if line.split("{")[0].split(" ")[0] == name and all(found.get(k) == v for k, v in labels.items()):
            return float(line.rsplit(" ", 1)[1])
    return None


def test_request_id_is_created_or_kept(client):
    created = client.get("/health").headers["x-request-id"]
    assert re.fullmatch(r"[0-9a-f]{32}", created)
    assert client.get("/health", headers={"X-Request-ID": "abc-123"}).headers["x-request-id"] == "abc-123"
    # Um id que poderia quebrar o log e trocado por um novo.
    replaced = client.get("/health", headers={"X-Request-ID": "a b\tc"}).headers["x-request-id"]
    assert replaced != "a b\tc" and re.fullmatch(r"[0-9a-f]{32}", replaced)


def test_logs_of_a_request_carry_its_id(client, caplog, monkeypatch):
    """Os registros feitos durante a requisicao, inclusive no endpoint sincrono e no erro nao tratado."""
    from app.modules.workers import service

    def failing(_):
        logging.getLogger("app.teste").warning("dentro do endpoint")
        raise RuntimeError("defeito")

    monkeypatch.setattr(service, "list_workers", failing)
    filter_ = RequestIdFilter()
    caplog.handler.addFilter(filter_)  # na aplicacao, o filtro fica no handler da raiz
    try:
        with caplog.at_level(logging.INFO):
            response = client.get("/api/v1/workers", headers={"X-Request-ID": "rastreio-1"})
    finally:
        caplog.handler.removeFilter(filter_)
    assert response.status_code == 500 and response.headers["x-request-id"] == "rastreio-1"
    records = {r.name: r for r in caplog.records if r.name in ("app.teste", "app.core.errors", "app.access")}
    assert {name: r.request_id for name, r in records.items()} == {
        "app.teste": "rastreio-1",
        "app.core.errors": "rastreio-1",
        "app.access": "rastreio-1",
    }
    entry = json.loads(JsonFormatter().format(records["app.access"]))
    assert entry["request_id"] == "rastreio-1" and entry["route"] == "/api/v1/workers"
    assert entry["status"] == 500 and entry["method"] == "GET" and entry["level"] == "INFO"
    assert "RuntimeError: defeito" in JsonFormatter().format(records["app.core.errors"])


def test_json_formatter_includes_request_id_and_exception():
    token = request_id.set("req-9")
    try:
        record = logging.makeLogRecord({"name": "x", "levelname": "ERROR", "msg": "falhou %s", "args": (1,)})
        try:
            raise ValueError("ruim")
        except ValueError:
            import sys

            record.exc_info = sys.exc_info()
        RequestIdFilter().filter(record)
        entry = json.loads(JsonFormatter().format(record))
    finally:
        request_id.reset(token)
    assert entry["message"] == "falhou 1" and entry["request_id"] == "req-9"
    assert "ValueError: ruim" in entry["exception"]


def test_metrics_count_requests_by_route_template(client, region):
    path = f"/api/v1/regions/{region['id']}"
    labels = {"method": "GET", "route": "/api/v1/regions/{region_id}", "status": "200"}
    before = sample(client.get("/metrics").text, "http_requests_total", **labels) or 0
    client.get(path)
    client.get(path)
    body = client.get("/metrics").text
    assert sample(body, "http_requests_total", **labels) == before + 2
    assert sample(body, "http_request_duration_seconds_count", route="/api/v1/regions/{region_id}") >= 2
    assert region["id"] not in body  # o caminho real nao vira rotulo
    assert sample(body, "ni_database_up") == 1
    assert "/metrics" not in client.get("/openapi.json").json()["paths"]


def test_metrics_reflect_model_evaluation_drift_and_swap(client, analysis_run):  # noqa: F811
    model = analysis_run["model_version"]
    run_id = analysis_run["id"]
    client.put(
        "/api/v1/model-evaluations", json={"analysis_run_id": run_id, "evaluations": [counts("unseen")]}
    )
    client.put(
        "/api/v1/drift-reports",
        json={
            "analysis_run_id": run_id,
            "reports": [
                report(),
                report("prb_utilization", value=0.9),
                report("prb_utilization", "ks", 0.3, 0.15),
            ],
        },
    )
    client.post("/api/v1/inference-stats", json=stat(model))
    body = client.get("/metrics").text
    labels = {"model": model["name"], "version": model["version"], "artifact": model["artifact_sha256"][:12]}
    p, r = 8 / 11, 6 / 8
    assert sample(body, "ni_model_f1", **labels, scope="unseen") == pytest.approx(2 * p * r / (p + r))
    assert sample(body, "ni_model_false_alerts_per_cell_day", **labels, scope="unseen") == pytest.approx(0.3)
    assert sample(body, "ni_model_f1", **labels, scope="seen") is None
    assert sample(body, "ni_data_drift_alerts", **labels) == 1  # PSI e KS da mesma variavel contam uma vez
    assert sample(body, "ni_data_drift_value", **labels, variable="prb_utilization", metric="psi") == 0.9
    assert sample(body, "ni_inference_p95_seconds", **labels) == pytest.approx(0.2)
    assert sample(body, "ni_model_active", **labels) is None
    promotions = sample(body, "ni_model_promotions_total")

    # A promocao aparece na coleta seguinte: a versao ativa e o contador de promocoes.
    identity = {key: model[key] for key in ("name", "version", "artifact_sha256", "details")}
    assert register(client, registration(**identity)) == model["id"]
    assert promote(client, model["id"]).status_code == 200
    body = client.get("/metrics").text
    assert sample(body, "ni_model_active", **labels) == 1
    assert sample(body, "ni_model_promotions_total") == promotions + 1


def test_heartbeats_and_readiness(client, session, kafka_up):
    assert client.get("/health/ready").json() == {
        "status": "UP",
        "database": "UP",
        "kafka": "UP",
        "workers": {},
    }
    response = client.put(
        "/api/v1/workers/detector/heartbeat", json={"started_at": STARTED, "details": {"runs": 2}}
    )
    assert response.status_code == 200
    beat = response.json()
    assert beat["alive"] and beat["details"] == {"runs": 2} and beat["age_seconds"] < 5
    client.put("/api/v1/workers/monitor/heartbeat", json={"started_at": STARTED})
    assert [item["name"] for item in client.get("/api/v1/workers").json()] == ["detector", "monitor"]
    assert client.get("/health/ready").json()["workers"] == {"detector": "UP", "monitor": "UP"}

    session.execute(
        text("UPDATE worker_heartbeats SET beat_at = now() - interval '10 minutes' WHERE name = 'monitor'")
    )
    response = client.get("/health/ready")
    assert response.status_code == 200  # parado nao derruba a API: quem a espera nao fica preso
    assert response.json() == {
        "status": "DEGRADED",
        "database": "UP",
        "kafka": "UP",
        "workers": {"detector": "UP", "monitor": "STALE"},
    }
    body = client.get("/metrics").text
    assert sample(body, "ni_worker_alive", worker="monitor") == 0
    assert sample(body, "ni_worker_heartbeat_age_seconds", worker="monitor") >= 600


def test_readiness_is_degraded_without_kafka(client):
    app.dependency_overrides[get_kafka_probe] = lambda: lambda: False
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["status"] == "DEGRADED" and response.json()["kafka"] == "DOWN"


@pytest.mark.parametrize("name", ["Detector", "1x", "a_b", "x" * 51])
def test_heartbeat_names_are_checked(client, name):
    response = client.put(f"/api/v1/workers/{name}/heartbeat", json={"started_at": STARTED})
    assert response.status_code == 422


def test_heartbeat_requires_operator(client):
    from app.api.security import current_user
    from app.modules.users.models import Role, User

    app.dependency_overrides[current_user] = lambda: User(username="leitora", role=Role.READER)
    assert client.put("/api/v1/workers/detector/heartbeat", json={"started_at": STARTED}).status_code == 403
    assert client.get("/api/v1/workers").status_code == 200


def test_uvicorn_access_log_stays_off_when_disabled():
    """--no-access-log esvazia os handlers do uvicorn.access; o formato JSON nao pode religa-lo."""
    from app.core.logging import configure_logging

    root, access = logging.getLogger(), logging.getLogger("uvicorn.access")
    saved = root.handlers[:], root.level, access.handlers[:], access.propagate
    try:
        access.handlers[:], access.propagate = [], False
        configure_logging("INFO", "json")
        assert access.propagate is False
        access.handlers[:] = [logging.NullHandler()]
        configure_logging("INFO", "json")
        assert access.propagate is True and access.handlers == []
    finally:
        root.handlers[:], root.level, access.handlers[:], access.propagate = saved

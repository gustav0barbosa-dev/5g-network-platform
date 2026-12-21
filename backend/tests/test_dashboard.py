import uuid

import pytest
from analysis_payload import START, analysis, anomaly, iso, simulation
from test_incidents import network, registered  # noqa: F401

from app.modules.analyses import risk_policy
from app.modules.references.service import BAND

SERIES, REFERENCES = "/api/v1/metrics/series", "/api/v1/seasonal-references"
METRIC_HEADER = (
    "cell_code,timestamp,rsrp,sinr,throughput_dl,throughput_ul,latency_ms,"
    "packet_loss,prb_utilization,active_connections,handover_success_rate,availability"
)


def test_overview_without_analysis(client, network):  # noqa: F811
    body = client.get("/api/v1/overview").json()
    assert body["cells"]["total"] == body["cells"]["online"] == 3
    assert body["active_incidents"] == 0 and body["average_risk"] is None
    (region,) = body["regions"]
    assert (region["cells"], region["average_risk"]) == (3, None)


def test_overview_counts_only_active_incidents(client, registered, region):  # noqa: F811
    params = {"analysis_run_id": registered["id"]}
    incidents = client.get("/api/v1/incidents", params=params).json()
    active = [item for item in incidents if item["status"] == "OPEN"]
    body = client.get("/api/v1/overview", params=params).json()
    assert body["active_incidents"] == len(active) == 3
    assert body["incidents_by_status"] == {"OPEN": 3, "ACKNOWLEDGED": 0, "RESOLVED": 0, "DISMISSED": 1}
    assert sum(body["active_by_severity"].values()) == 3
    average = sum(item["risk_score"] for item in active) / 3
    assert body["average_risk"] == pytest.approx(average, abs=0.01)
    (found,) = body["regions"]
    assert found["region"]["id"] == region["id"]
    assert found["max_risk"] == max(item["risk_score"] for item in active)

    client.patch(f"/api/v1/incidents/{active[0]['id']}/status", json={"status": "RESOLVED"})
    assert client.get("/api/v1/overview", params=params).json()["active_incidents"] == 2
    unknown = {"analysis_run_id": str(uuid.uuid4())}
    assert client.get("/api/v1/overview", params=unknown).status_code == 404


def test_risk_summary(client, registered):  # noqa: F811
    body = client.get("/api/v1/risk-summary", params={"analysis_run_id": registered["id"]}).json()
    assert body["anomalies"] == 5 == sum(item["anomalies"] for item in body["histogram"])
    assert sum(body["by_severity"].values()) == 5
    scores = [item["score"] for item in body["top"]]
    assert scores == sorted(scores, reverse=True) and len(scores) == 5
    first = body["top"][0]
    assert sum(first["points"].values()) == pytest.approx(first["score"], abs=0.1)
    severities = [item["severity"] for item in body["composition"]]
    assert severities == [s for s in ("CRITICAL", "HIGH", "MEDIUM", "LOW") if s in severities]
    assert sum(body["weights"].values()) == pytest.approx(1)


def test_risk_summary_of_an_empty_analysis(client, network):  # noqa: F811
    body = analysis(network[0], [])
    assert client.post("/api/v1/analyses", json=body).status_code == 201
    summary = client.get("/api/v1/risk-summary", params={"analysis_run_id": body["id"]}).json()
    assert summary["average_score"] is None and summary["top"] == summary["composition"] == []


def test_contributions_add_up_to_the_score():
    known = {
        "deviation": 0.9,
        "affected_indicators": 0.3,
        "persistence": 0.5,
        "user_impact": 0.2,
        "spread": 0.7,
    }
    for components in (known, known | {"spread": None}):
        points = risk_policy.contributions("risk-v1", components)
        score = risk_policy.risk_score("risk-v1", components, outage=False)
        assert sum(points.values()) == pytest.approx(score, abs=0.05)


def test_assessment_brings_the_points(client, registered):  # noqa: F811
    detail = client.get(f"/api/v1/anomalies/{registered['anomalies'][0]['id']}").json()
    item = detail["assessments"][0]
    assert sum(item["points"].values()) == pytest.approx(item["score"], abs=0.1)


@pytest.fixture
def measured(client, network):  # noqa: F811
    """13 medicoes da primeira celula: 00:00 a 01:00 em UTC, com latencia 10, 11, ..."""
    code = network[1][0]
    rows = [
        f"{code},2026-01-05T{n // 12:02}:{n % 12 * 5:02}:00Z,-90,15,500,60,{10 + n},0.1,40,100,,100"
        for n in range(13)
    ]
    file = ("m.csv", "\n".join([METRIC_HEADER, *rows]))
    assert client.post("/api/v1/ingestions", files={"file": file}).json()["accepted"] == 13
    return client.get(f"/api/v1/cells/by-code/{code}").json()["id"]


def series(client, cell_id, **params):
    period = {"start": "2026-01-05T00:00:00Z", "end": "2026-01-06T00:00:00Z"}
    return client.get(SERIES, params={"cell_id": cell_id, **period, **params})


def test_series_aggregates_in_the_database(client, measured):
    by_bucket = {bucket: series(client, measured, bucket=bucket).json() for bucket in ("5m", "1h", "1d")}
    assert [len(by_bucket[name]["points"]) for name in ("5m", "1h", "1d")] == [13, 2, 1]
    first, second = by_bucket["1h"]["points"]
    assert (first["samples"], second["samples"]) == (12, 1)
    assert first["latency_ms"] == pytest.approx(15.5) and second["latency_ms"] == 22
    assert first["handover_success_rate"] is None and first["expected"] == {}
    assert by_bucket["1d"]["points"][0]["latency_ms"] == pytest.approx(16)


def test_series_limits(client, measured):
    assert series(client, measured, end="2026-01-05T00:00:00Z").status_code == 422
    long = series(client, measured, end="2026-01-11T00:00:00Z")
    assert long.status_code == 422 and "longo demais" in long.json()["error"]["message"]
    assert series(client, measured, end="2026-01-11T00:00:00Z", bucket="1h").status_code == 200
    assert series(client, str(uuid.uuid4())).status_code == 404


def test_series_follows_the_last_measurement(client, measured):
    body = client.get(SERIES, params={"cell_id": measured, "hours": 1}).json()
    assert body["points"][-1]["timestamp"] == "2026-01-05T01:00:00Z"
    assert len(body["points"]) == 12
    empty = client.get("/api/v1/cells").json()[-1]["id"]
    assert client.get(SERIES, params={"cell_id": empty}).json()["points"] == []


def reference(body, codes, **changes):
    values = {"latency_ms": [float(hour) for hour in range(48)], "sinr": [None] * 48}
    cells = [{"cell_code": c, "median": values, "scale": {"latency_ms": [0.5] * 48}} for c in codes]
    content = {"model_version": body["model_version"], "timezone": "America/Sao_Paulo", "cells": cells}
    return content | changes


def test_expected_band_follows_the_local_hour(client, network):  # noqa: F811
    run_id, codes = network
    body = analysis(run_id, [anomaly(codes[0], 60, 90, "congestion", "congestion")])
    assert client.post("/api/v1/analyses", json=body).status_code == 201
    lines = [METRIC_HEADER.replace("cell_code,", "cell_code,source,simulation_run_id,")]
    # 12:30 UTC de segunda e 12:30 UTC de sabado sao 9:30 em Sao Paulo: grupos 9 e 24 + 9.
    for day in ("05", "10"):
        lines.append(f"{codes[0]},simulator,{run_id},2026-01-{day}T12:30:00Z,-90,15,500,60,10,0.1,40,9,,100")
    accepted = client.post("/api/v1/ingestions", files={"file": ("s.csv", "\n".join(lines))}).json()
    assert accepted["accepted"] == 2, accepted
    cell = client.get(f"/api/v1/cells/by-code/{codes[0]}").json()["id"]
    params = {"end": "2026-01-12T00:00:00Z", "bucket": "1h", "analysis_run_id": body["id"]}
    assert series(client, cell, **params).json()["points"][0]["expected"] == {}

    for _ in range(2):  # repetir e seguro
        assert client.put(REFERENCES, json=reference(body, codes)).json() == {"cells": 3}
    points = series(client, cell, **params).json()["points"]
    assert [point["expected"]["latency_ms"]["median"] for point in points] == [9, 33]
    assert points[0]["expected"] == {"latency_ms": {"low": 9 - BAND / 2, "median": 9, "high": 9 + BAND / 2}}
    assert series(client, cell, **params | {"bucket": "1d"}).json()["points"][0]["expected"] == {}
    # Sem analise, vale a referencia publicada por ultimo; sem simulacao, nao ha faixa.
    without = {"end": params["end"], "bucket": "1h"}
    found = series(client, cell, **without, simulation_run_id=run_id).json()["points"]
    assert [point["expected"] for point in found] == [point["expected"] for point in points]
    assert series(client, cell, **without).json()["points"][0]["expected"] == {}
    other = simulation([]) | {"started_at": iso(START)}
    client.post("/api/v1/simulations", json=other)
    assert series(client, cell, **params, simulation_run_id=other["id"]).status_code == 422


def test_invalid_references(client, network):  # noqa: F811
    body = analysis(network[0], [])
    assert client.put(REFERENCES, json=reference(body, ["CELL-NAO"])).status_code == 404
    assert client.put(REFERENCES, json=reference(body, network[1], timezone="Marte")).status_code == 422
    short = reference(body, network[1])
    short["cells"][0]["median"] = {"latency_ms": [1.0]}
    assert client.put(REFERENCES, json=short).status_code == 422

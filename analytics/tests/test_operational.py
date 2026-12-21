import json
import shutil

import httpx
import numpy as np
import pytest
from conftest import Builder

from network_analytics import cli, operational
from network_analytics.artifact import save_artifact
from network_analytics.dataset import INDICATORS, Shares, load_metrics
from network_analytics.explain import summary
from network_analytics.operational import (
    analysis_document,
    analyze_period,
    load_operational,
    reference_document,
    train_classifier,
    write_analysis,
)
from network_analytics.publisher import publish
from network_analytics.training import train

GRID = ({"max_depth": 2, "n_estimators": 20, "learning_rate": 0.3},)
KINDS = ("congestion", "interference", "backhaul_degradation")
LOSS = INDICATORS.index("packet_loss")


def busy_network(seed: int = 3) -> Builder:
    """Eventos de todos os tipos e picos normais sem rotulo, para haver alertas falsos."""
    builder = Builder(cells=4, days=21, interval=15, seed=seed)
    rng = np.random.default_rng(seed)
    for number, code in enumerate(builder.codes):
        for slot, start in enumerate(range(60 + 7 * number, builder.steps - 40, 90)):
            kind = KINDS[(slot + number) % 3] if slot % 7 else "outage"
            builder.add_event(code, kind, start, start + int(rng.integers(6, 14)))
            spike = start + 45
            builder.values[code][spike : spike + 3, LOSS] += 0.6
    return builder


@pytest.fixture(scope="module")
def trained(tmp_path_factory):
    folder = busy_network().save(tmp_path_factory.mktemp("busy"))
    detector = tmp_path_factory.mktemp("detector")
    save_artifact(
        train(
            folder,
            forest_grid=({"n_estimators": 10, "max_samples": 256, "max_features": 1.0},),
            lof_grid=({"n_neighbors": 20},),
        ),
        detector,
    )
    output = tmp_path_factory.mktemp("operational")
    train_classifier(detector, folder, output, grid=GRID)
    return folder, detector, output


def file_bytes(folder):
    return {path.name: path.read_bytes() for path in sorted(folder.rglob("*")) if path.is_file()}


def test_training_is_reproducible_and_ignores_test_labels(trained, tmp_path):
    folder, detector, output = trained
    copy = tmp_path / "dataset"
    shutil.copytree(folder, copy)
    events = json.loads((copy / "events.json").read_text(encoding="utf-8"))
    test_start = load_metrics(copy).manifest.boundary(Shares().before_test)
    kept = [e for e in events if e["started_at"] < operational.isoformat(test_start)]
    assert len(kept) < len(events)
    (copy / "events.json").write_text(json.dumps(kept), encoding="utf-8")
    again = tmp_path / "again"
    train_classifier(detector, copy, again, grid=GRID)
    assert file_bytes(again) == file_bytes(output)


def test_artifact_is_self_contained_and_checked(trained, tmp_path):
    _, _, output = trained
    loaded = load_operational(output)
    detector = json.loads((trained[1] / "metadata.json").read_text(encoding="utf-8"))
    assert loaded.detector.selected.name == detector["selected_detector"]
    metadata = json.loads((output / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["detector"]["sha256"]
    assert "T" not in json.dumps(metadata["libraries"])
    broken = tmp_path / "broken"
    shutil.copytree(output, broken)
    model = next(broken.glob("xgboost-*.json"))
    model.write_text(model.read_text(encoding="utf-8").replace("1", "2", 1), encoding="utf-8")
    with pytest.raises(operational.AnalyticsError, match="diferente do registrado"):
        load_operational(broken)


def test_analyze_is_deterministic_and_ignores_the_answer_key(trained, tmp_path):
    folder, _, output = trained
    loaded = load_operational(output)
    first = analysis_document(loaded, folder, new_network=False)
    copy = tmp_path / "copy"
    shutil.copytree(folder, copy)
    (copy / "events.json").unlink()
    without = analysis_document(load_operational(output), copy, new_network=False)
    assert without == first
    (copy / "events.json").write_text("[]", encoding="utf-8")
    assert analysis_document(loaded, copy, new_network=False) == first
    assert first["anomalies"]
    ids = [anomaly["id"] for anomaly in first["anomalies"]]
    assert len(set(ids)) == len(ids)


def test_analysis_content(trained):
    folder, _, output = trained
    document = analysis_document(load_operational(output), folder, new_network=False)
    rules = {anomaly["rule"] for anomaly in document["anomalies"]}
    assert rules == {document["model_version"]["details"]["detector"], "outage"}
    for anomaly in document["anomalies"]:
        stages = [item["stage"] for item in anomaly["assessments"]]
        assert stages[0] == "confirmation"
        methods = {(item["method"], item["stage"]) for item in anomaly["explanations"]}
        for assessment in anomaly["assessments"]:
            assert 0 <= assessment["score"] <= 100
            if anomaly["rule"] == "outage":
                assert assessment["classification"] == "outage" and assessment["score"] >= 50
                assert assessment["confidence"] is None
            else:
                assert ("seasonal_deviation", assessment["stage"]) in methods
        if anomaly["rule"] != "outage":
            detection = next(
                item for item in anomaly["explanations"] if item["method"] == "seasonal_deviation"
            )
            assert len(detection["factors"]) == 3
            assert {"observed", "expected", "unfavorable"} <= set(detection["factors"][0])
            assert detection["summary"].endswith(".")


@pytest.mark.parametrize("stage", ["confirmation", "final"])
def test_cutting_after_a_moment_keeps_its_assessment(trained, stage):
    folder, _, output = trained
    loaded = load_operational(output)
    metrics = load_metrics(folder)
    limits = (metrics.manifest.start, metrics.manifest.end)

    def assessments(data):
        _, results = analyze_period(loaded, data, limits, new_network=False)
        return {
            (r.case.cell, r.case.rule, r.case.start): {
                name: (s["classification"], s["confidence"], s["risk"]) for name, s in stages.items()
            }
            for r, stages in results
        }

    complete = assessments(metrics)
    checked = 0
    for key, stages in list(complete.items())[::5]:
        if stage not in stages:
            continue
        instant = stages[stage][2].time
        partial = assessments(metrics.select(metrics.time <= instant))
        assert partial[key][stage] == stages[stage]
        checked += 1
        if checked == 3:
            break
    assert checked


def test_summary_sentence():
    factors = [
        {
            "indicator": "latency_ms",
            "deviation": 6.1,
            "observed": 25.94,
            "expected": 11.71,
            "unfavorable": True,
        },
        {
            "indicator": "prb_utilization",
            "deviation": 0.4,
            "observed": 41,
            "expected": 40,
            "unfavorable": True,
        },
    ]
    assert summary(factors, "backhaul_degradation") == (
        "Latência 25,9 ms, contra 11,7 ms esperados para a célula neste horário, com ocupação normal: "
        "compatível com degradação de backhaul."
    )


def respond(status, body=None):
    def handler(request):
        return httpx.Response(status, json=body if body is not None else {"id": "x"})

    return httpx.Client(base_url="http://api/api/v1", transport=httpx.MockTransport(handler))


def test_publish_statuses():
    assert publish({"id": "a", "anomalies": []}, respond(201)) == 201
    assert publish({"id": "a", "anomalies": []}, respond(200)) == 200
    error = {"error": {"code": "conflict", "message": "Análise já existe", "details": []}}
    with pytest.raises(operational.AnalyticsError, match="409.*Análise já existe"):
        publish({"id": "a"}, respond(409, error))
    with pytest.raises(operational.AnalyticsError, match="500"):
        publish(
            {"id": "a"}, respond(500, {"error": {"code": "internal_error", "message": "Erro", "details": []}})
        )


def test_publish_with_the_api_down(trained, tmp_path, capsys):
    folder, _, output = trained
    assert (
        cli.main(["analyze", "--artifact", str(output), "--dataset", str(folder), "--output", str(tmp_path)])
        == 0
    )
    capsys.readouterr()
    code = cli.main(["publish", str(tmp_path), "--api-url", "http://127.0.0.1:9/api/v1", "--timeout", "2"])
    assert code == 1
    message = capsys.readouterr().err
    # Conforme o sistema, a porta fechada recusa a conexao ou deixa o tempo esgotar: as duas mensagens servem.
    assert message.startswith(("Erro: Não foi possível acessar a API", "Erro: A API não respondeu a tempo"))
    assert "Traceback" not in message
    assert cli.main(["publish", str(tmp_path / "nada"), "--api-url", "http://127.0.0.1:9/api/v1"]) == 1
    assert "analysis.json" in capsys.readouterr().err


def test_publish_timeout():
    def handler(request):
        raise httpx.ReadTimeout("lento", request=request)

    client = httpx.Client(base_url="http://api/api/v1", transport=httpx.MockTransport(handler))
    with pytest.raises(operational.AnalyticsError, match="reenvio não duplica"):
        publish({"id": "a"}, client)


def test_reference_document(trained):
    operational = load_operational(trained[2])
    cells = operational.detector.reference.cells
    document = reference_document(operational, [cells[0], "OUTRA-001"])
    (item,) = document["cells"]
    assert item["cell_code"] == cells[0] and set(item["median"]) == set(item["scale"]) == set(INDICATORS)
    assert all(len(values) == 48 for values in item["median"].values())
    json.dumps(document, allow_nan=False)
    assert reference_document(operational, ["OUTRA-001"]) is None


def test_publish_with_the_reference(trained, tmp_path, monkeypatch, capsys):
    folder, _, artifact = trained
    write_analysis(analysis_document(load_operational(artifact), folder, new_network=False), tmp_path)
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path, json.loads(request.read())))
        return httpx.Response(201 if request.method == "POST" else 200, json={})

    def client(_):
        return httpx.Client(base_url="http://api.test/api/v1", transport=httpx.MockTransport(handler))

    monkeypatch.setattr(cli, "_client", client)
    command = ["publish", str(tmp_path), "--api-url", "http://api.test/api/v1", "--artifact", str(artifact)]
    assert cli.main(command) == 0
    assert [call[:2] for call in calls] == [
        ("POST", "/api/v1/analyses"),
        ("PUT", "/api/v1/seasonal-references"),
    ]
    assert calls[0][2]["model_version"] == calls[1][2]["model_version"]

    other = json.loads((tmp_path / "analysis.json").read_text(encoding="utf-8"))
    other["model_version"]["artifact_sha256"] = "0" * 64
    write_analysis(other, tmp_path)
    assert cli.main(command) == 1 and len(calls) == 2
    assert "não é o artefato" in capsys.readouterr().err

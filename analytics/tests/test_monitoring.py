"""Avaliacao continua e drift das analises concluidas, contra uma API falsa com o dataset dos testes."""

import json
import logging
import shutil
from dataclasses import replace
from urllib.parse import parse_qs

import httpx
import numpy as np
import pytest
from test_operational import trained  # noqa: F401

from network_analytics import cli
from network_analytics.catalog import Artifacts
from network_analytics.dataset import DAY, INDICATORS, isoformat, load_answer_key, load_metrics
from network_analytics.drift import KS_THRESHOLD, PSI_THRESHOLD, REFERENCE, compare, load_reference, variables
from network_analytics.errors import AnalyticsError
from network_analytics.monitor import Monitor, evaluation_counts, split_scopes
from network_analytics.operational import analysis_document, load_operational, registration_document

API = "http://api/api/v1"
PRB, CONNECTIONS = INDICATORS.index("prb_utilization"), INDICATORS.index("active_connections")


@pytest.fixture(scope="module")
def world(trained):  # noqa: F811
    """O que a API teria depois de uma analise em lote do dataset do treino."""
    folder, _, output = trained
    operational = load_operational(output)
    metrics = load_metrics(folder)
    manifest = metrics.manifest
    document = analysis_document(operational, folder, new_network=False)
    registration = registration_document(operational)
    model = {"id": "modelo", **registration, "registered_at": "2026-12-22T10:00:00Z"}
    simulation = {
        "id": manifest.simulation_run_id,
        "started_at": isoformat(manifest.start),
        "finished_at": isoformat(manifest.end),
        "parameters": {
            "config": {
                "timezone": manifest.timezone,
                "interval_minutes": manifest.interval_minutes,
                "region": {"name": "Teste", "state": "SP"},
                "cells": {"count": len(manifest.cells), "prefix": "CELL"},
            }
        },
    }
    events = json.loads((folder / "events.json").read_text(encoding="utf-8"))
    analysis = {
        "id": document["id"],
        "status": "completed",
        "model_version": {"id": "modelo"},
        "simulation_run_id": manifest.simulation_run_id,
        "started_at": document["started_at"],
        "ended_at": document["ended_at"],
    }
    return {
        "folder": folder,
        "output": output,
        "operational": operational,
        "metrics": metrics,
        "model": model,
        "simulation": simulation,
        "events": events,
        "anomalies": document["anomalies"],
        "analysis": analysis,
    }


class FakeApi:
    def __init__(self, world: dict, scale: float = 1.0) -> None:
        self.world, self.scale = world, scale
        self.stored: dict[str, list] = {"/model-evaluations": [], "/drift-reports": []}
        self.puts: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v1")
        query = {key: values[0] for key, values in parse_qs(request.url.query.decode()).items()}
        if request.method == "PUT":
            self.puts.append(path)
            self.stored[path] = json.loads(request.content)[
                "evaluations" if "evaluations" in path else "reports"
            ]
            return httpx.Response(200, json=[])
        world = self.world
        routes = {
            "/analyses": [world["analysis"]],
            "/model-evaluations": self.stored["/model-evaluations"],
            "/drift-reports": self.stored["/drift-reports"],
            "/model-versions/modelo": world["model"],
            f"/simulations/{world['simulation']['id']}": world["simulation"],
            f"/simulations/{world['simulation']['id']}/events": world["events"],
            "/anomalies": world["anomalies"],
        }
        if path.startswith("/cells/by-code/"):
            return httpx.Response(200, json={"id": path.rsplit("/", 1)[1]})
        content = self._metrics(query) if path == "/metrics" else routes[path]
        if isinstance(content, list):
            start = int(query.get("offset", 0))
            content = content[start : start + int(query.get("limit", 100))]
        return httpx.Response(200, json=content)

    def _metrics(self, query: dict) -> list[dict]:
        metrics = self.world["metrics"]
        cell = metrics.manifest.cells.index(query["cell_id"])
        rows = np.flatnonzero(metrics.cell == cell)
        result = []
        for row in rows:
            values = metrics.values[row].copy()
            values[[PRB, CONNECTIONS]] *= self.scale
            result.append(
                {
                    "timestamp": isoformat(int(metrics.time[row])),
                    **{
                        name: None if np.isnan(v) else float(v)
                        for name, v in zip(INDICATORS, values, strict=True)
                    },
                    "availability": float(metrics.availability[row]),
                }
            )
        return result

    def client(self) -> httpx.Client:
        return httpx.Client(base_url=API, transport=httpx.MockTransport(self))


def test_drift_reference_is_written_with_the_artifact(world):
    reference = load_reference(world["output"])
    train = world["operational"].detector.metadata["periods"]["train"]
    assert reference["period"] == train
    assert reference["thresholds"] == {"psi": PSI_THRESHOLD, "ks": KS_THRESHOLD}
    assert {key.split(":")[0] for key in reference["variables"]} == {"indicator", "feature"}
    stored = reference["variables"]["indicator:latency_ms"]
    assert len(stored["shares"]) == len(stored["edges"]) + 1 and sum(stored["shares"]) == pytest.approx(1)
    assert stored["sample"] == sorted(stored["sample"])


def test_drift_reference_command_checks_the_dataset(world, tmp_path, capsys):
    copy = tmp_path / "artifact"
    shutil.copytree(world["output"], copy)
    (copy / REFERENCE).unlink()
    with pytest.raises(AnalyticsError, match="drift-reference"):
        load_reference(copy)
    other = tmp_path / "other"
    shutil.copytree(world["folder"], other)
    (other / "events.json").write_text("[]", encoding="utf-8")  # o gabarito nao entra no hash
    first = sorted(other.glob("metrics-*"))[0]
    first.write_bytes(first.read_bytes() + b" ")
    assert cli.main(["drift-reference", "--artifact", str(copy), "--dataset", str(other)]) == 1
    assert "não é o dataset do treino" in capsys.readouterr().err
    assert cli.main(["drift-reference", "--artifact", str(copy), "--dataset", str(world["folder"])]) == 0
    assert (copy / REFERENCE).read_bytes() == (world["output"] / REFERENCE).read_bytes()


def test_compare_flags_only_the_shifted_variables(world):
    metrics, operational = world["metrics"], world["operational"]
    profile = load_reference(world["output"])
    limits = (metrics.manifest.start, metrics.manifest.end)
    same = compare(profile, variables(metrics, operational.detector.reference, limits))
    assert len(same) == 2 * 2 * len(INDICATORS) and not [item for item in same if item["alert"]]

    values = metrics.values.copy()
    values[:, [PRB, CONNECTIONS]] *= 1.4
    shifted = compare(
        profile, variables(replace(metrics, values=values), operational.detector.reference, limits)
    )
    flagged = {(item["kind"], item["variable"]) for item in shifted if item["alert"]}
    assert ("indicator", "prb_utilization") in flagged and ("feature", "active_connections") in flagged
    assert {variable for _, variable in flagged} <= {"prb_utilization", "active_connections"}
    for item in shifted:
        assert item["alert"] == (item["value"] >= item["threshold"])
        assert (item["p_value"] is None) == (item["metric"] == "psi")


def test_without_seasonal_reference_only_indicators():
    from network_analytics.dataset import Manifest, Metrics

    manifest = Manifest("x", "UTC", 15, 0, DAY, ("A-001",), (), 0)
    rng = np.random.default_rng(0)
    metrics = Metrics(
        manifest, np.zeros(50, int), np.arange(50) * 900_000_000, rng.normal(size=(50, 9)), np.full(50, 100.0)
    )
    assert {kind for kind, _ in variables(metrics, None, (0, DAY))} == {"indicator"}


def test_scopes_split_the_training_simulation_at_the_end_of_validation(world):
    model, run = world["model"], world["simulation"]["id"]
    validation_end = world["operational"].detector.metadata["periods"]["validation"][1]
    from network_analytics.dataset import _parse_instant

    end = _parse_instant(validation_end)
    assert split_scopes((end - DAY, end + DAY), model, run) == [
        ("seen", (end - DAY, end)),
        ("unseen", (end, end + DAY)),
    ]
    assert split_scopes((end, end + DAY), model, run) == [("unseen", (end, end + DAY))]
    assert split_scopes((end - 2 * DAY, end), model, run) == [("seen", (end - 2 * DAY, end))]
    assert split_scopes((end - DAY, end + DAY), model, "outra") == [("unseen", (end - DAY, end + DAY))]


def test_counts_match_the_offline_evaluation(world):
    """As contagens a partir das respostas da API batem com o gabarito do dataset."""
    manifest = world["metrics"].manifest
    limits = (manifest.start, manifest.end)
    counts = evaluation_counts(manifest, world["anomalies"], world["events"], limits)
    lof = [item for item in world["anomalies"] if item["rule"] != "outage"]
    events = load_answer_key(world["folder"], manifest)
    expected_events = [e for e in events if e.event_type != "outage"]
    assert counts["alerts"] == len(lof) > 0
    assert counts["events"] == len(expected_events)
    assert counts["cells"] == 4 and counts["cell_days"] == pytest.approx(4 * 21)
    assert 0 < counts["events_detected"] <= counts["events"]
    assert counts["false_alerts"] + counts["outage_only_alerts"] <= counts["alerts"]


def test_monitor_evaluates_then_waits_for_the_artifact_then_measures_drift(world, tmp_path, caplog):
    api = FakeApi(world)
    with api.client() as client:
        monitor = Monitor(client, Artifacts(None, [tmp_path]))
        with caplog.at_level(logging.WARNING, logger="network_analytics.monitor"):
            assert monitor.round() == 0
            assert monitor.round() == 0
        assert api.puts == ["/model-evaluations"]
        assert caplog.text.count("adiado") == 1
        scopes = [item["scope"] for item in api.stored["/model-evaluations"]]
        assert scopes == ["seen", "unseen"]
        seen, unseen = api.stored["/model-evaluations"]
        assert (
            seen["period_end"]
            == unseen["period_start"]
            == world["model"]["validation"]["periods"]["validation"][1]
        )

        shutil.copytree(world["output"], tmp_path / "v1")
        assert monitor.round() == 1
        assert api.puts == ["/model-evaluations", "/drift-reports"]
        reports = api.stored["/drift-reports"]
        assert len(reports) == 2 * 2 * len(INDICATORS) and not [r for r in reports if r["alert"]]
        assert reports[0]["reference_start"] == world["model"]["validation"]["periods"]["train"][0]
        assert monitor.round() == 0  # nada novo


def test_monitor_flags_traffic_drift(world, tmp_path):
    api = FakeApi(world, scale=1.4)
    shutil.copytree(world["output"], tmp_path / "v1")
    with api.client() as client:
        assert Monitor(client, Artifacts(None, [tmp_path])).round() == 1
    flagged = {r["variable"] for r in api.stored["/drift-reports"] if r["alert"]}
    assert flagged == {"prb_utilization", "active_connections"}


def test_monitor_skips_unregistered_versions_and_resumes_after_restart(world, tmp_path):
    unregistered = {**world, "model": {**world["model"], "registered_at": None}}
    api = FakeApi(unregistered)
    with api.client() as client:
        assert Monitor(client, Artifacts(None, [tmp_path])).round() == 0
    assert api.puts == []

    api = FakeApi(world)
    api.stored = {"/model-evaluations": [{"scope": "seen"}], "/drift-reports": [{"metric": "psi"}]}
    with api.client() as client:
        assert Monitor(client, Artifacts(None, [tmp_path])).round() == 1  # ja gravado: nao refaz
    assert api.puts == []

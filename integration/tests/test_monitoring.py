"""Avaliacao continua e drift de ponta a ponta: duas simulacoes pelo detector, depois o monitor.

A primeira e o comeco do dataset do treino (dados vistos). A segunda e a mesma rede com o trafego subindo ao
longo do mes, transmitida a partir do fim: dados nao vistos, com drift nos indicadores de trafego.
"""

import json
import urllib.request

import pytest
import yaml
from platform_5g import Platform, command, wait_for
from test_streaming import CONFIG, artifact, dataset  # noqa: F401

TREND = 0.6
# O fim do mes do dataset (mixed.yaml): o trafego ja subiu perto de TREND.
TREND_START = "2026-01-31T00:00:00-03:00"


@pytest.fixture(scope="module")
def trend_dataset(tmp_path_factory):
    folder = tmp_path_factory.mktemp("trend")
    config = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    config["scenario"] = "mixed-trend"
    config["traffic_trend"] = {"change": TREND}
    path = folder / "trend.yaml"
    path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
    output = folder / "dataset"
    command("simulator", "network_simulator", "generate", "--config", str(path), "--output", str(output))
    return output


def completed(platform: Platform) -> int:
    return platform.query("SELECT count(*) FROM analysis_runs WHERE status = 'completed'")[0][0]


def test_monitor_evaluates_and_flags_drift(dataset, trend_dataset, artifact, tmp_path):  # noqa: F811
    with Platform(tmp_path, artifact) as platform:
        api = ("--api-url", platform.api_url)
        command("analytics", "network_analytics", "register", "--artifact", str(artifact), *api, "--promote")
        for worker in platform.workers:
            worker.start()
        command("simulator", *platform.stream_arguments(dataset, "--speed", "max", "--hours", "24"))
        wait_for(lambda: completed(platform) == 1, 120, "a análise dos dados vistos")
        command(
            "simulator",
            *platform.stream_arguments(
                trend_dataset, "--speed", "max", "--start", TREND_START, "--hours", "72"
            ),
        )
        wait_for(lambda: completed(platform) == 2, 180, "a análise com drift")

        # O artefato esta em uma subpasta de artifact.parent, ao lado do detector sem classificador.
        command(
            "analytics", "network_analytics", "monitor", "--once", "--artifacts", str(artifact.parent), *api
        )

        runs = dict(
            platform.query(
                "SELECT r.id::text, s.scenario FROM analysis_runs r"
                " JOIN simulation_runs s ON s.id = r.simulation_run_id"
            )
        )
        seen, trend = sorted(runs, key=lambda run: runs[run] != "mixed")
        scopes = platform.query("SELECT analysis_run_id::text, scope, events, alerts FROM model_evaluations")
        assert {(run, scope) for run, scope, _, _ in scopes} == {(seen, "seen"), (trend, "unseen")}
        assert all(events > 0 and alerts > 0 for _, _, events, alerts in scopes)

        flagged = {
            run: {
                variable
                for (variable,) in platform.query(
                    "SELECT DISTINCT variable FROM data_drift_reports"
                    f" WHERE analysis_run_id = '{run}' AND alert"
                )
            }
            for run in (seen, trend)
        }
        assert {"prb_utilization", "active_connections"} <= flagged[trend], flagged
        assert not {"prb_utilization", "active_connections"} & flagged[seen], flagged
        assert platform.count("data_drift_reports") == 2 * 2 * 2 * 9  # 2 analises, 2 tipos, 2 metricas

        # O mesmo resultado pela API: metricas para o Prometheus e o sinal de vida de cada processo.
        root = platform.api_url.removesuffix("/api/v1")
        metrics = urllib.request.urlopen(f"{root}/metrics", timeout=10).read().decode()
        assert "ni_model_f1{" in metrics and 'scope="seen"' in metrics and 'scope="unseen"' in metrics
        assert "ni_data_drift_alerts{" in metrics
        ready = json.loads(urllib.request.urlopen(f"{root}/health/ready", timeout=10).read())
        assert ready["status"] == "UP", ready
        assert set(ready["workers"]) == {"metrics-consumer", "analyses-consumer", "detector", "monitor"}

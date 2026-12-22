"""Troca da versao ativa com o detector rodando: a simulacao seguinte usa o artefato novo, sem reiniciar."""

import hashlib
import json
import shutil

import pytest
from platform_5g import Platform, command, wait_for
from test_streaming import artifact, dataset  # noqa: F401

HOURS = "24"
# Uma degradacao injetada: outra configuracao, e por isso outra simulacao, na mesma rede.
SCENARIO = """
scenario: troca-de-modelo
keep_events: false
events:
  - cell_code: SIM-003
    event_type: backhaul_degradation
    severity: 0.7
    after_minutes: 480
    duration_minutes: 120
"""


@pytest.fixture(scope="module")
def versions(artifact, tmp_path_factory):  # noqa: F811
    """Duas versoes do mesmo modelo, com SHA-256 diferentes: so o metadata.json muda de formatacao."""
    root = tmp_path_factory.mktemp("artifacts")
    for name in ("v1", "v2"):
        shutil.copytree(artifact, root / name)
    metadata = root / "v2" / "metadata.json"
    metadata.write_text(
        json.dumps(json.loads(metadata.read_text(encoding="utf-8")), indent=1), encoding="utf-8"
    )
    return root


def analyses(platform: Platform) -> dict[str, tuple[str, str]]:
    """Simulacao: (SHA-256 do artefato, status) da analise continua dela."""
    rows = platform.query(
        "SELECT r.simulation_run_id, m.artifact_sha256, r.status FROM analysis_runs r "
        "JOIN model_versions m ON m.id = r.model_version_id WHERE r.mode = 'stream'"
    )
    return {str(run): (sha, status) for run, sha, status in rows}


def sha256_of(folder) -> str:
    return hashlib.sha256((folder / "metadata.json").read_bytes()).hexdigest()


def test_promotion_reaches_the_running_detector(dataset, versions, tmp_path):  # noqa: F811
    first, second = sha256_of(versions / "v1"), sha256_of(versions / "v2")
    with Platform(tmp_path, versions / "v1", versions) as platform:
        api = ("--api-url", platform.api_url)
        command(
            "analytics",
            "network_analytics",
            "register",
            "--artifact",
            str(versions / "v1"),
            *api,
            "--promote",
        )
        for worker in platform.workers:
            worker.start()
        pid = platform.detector.process.pid

        command("simulator", *platform.stream_arguments(dataset, "--speed", "max", "--hours", HOURS))
        wait_for(
            lambda: [s for _, s in analyses(platform).values()] == ["completed"], 120, "a primeira análise"
        )
        (before,) = analyses(platform).values()
        assert before[0] == first

        output = command(
            "analytics",
            *("network_analytics", "register", "--artifact", str(versions / "v2"), *api),
            *("--promote", "--note", "teste de troca"),
        )
        assert "Promovida a ativa" in output
        wait_for(lambda: "Modelo trocado" in platform.detector.text(), 30, "a troca no detector")

        scenario = tmp_path / "scenario.yaml"
        scenario.write_text(SCENARIO, encoding="utf-8")
        injected = ("--scenario", str(scenario), "--output", str(tmp_path / "injected"))
        command(
            "simulator", *platform.stream_arguments(dataset, "--speed", "max", "--hours", HOURS, *injected)
        )
        wait_for(
            lambda: sorted(s for _, s in analyses(platform).values()) == ["completed", "completed"],
            120,
            "a segunda análise",
        )
        assert sorted(sha for sha, _ in analyses(platform).values()) == sorted([first, second])
        assert platform.detector.alive() and platform.detector.process.pid == pid

        history = platform.query(
            "SELECT m.artifact_sha256, e.event_type, e.to_status, e.note FROM model_version_events e "
            "JOIN model_versions m ON m.id = e.model_version_id "
            "ORDER BY e.occurred_at, e.event_type = 'promoted'"
        )
        assert [row[1:3] for row in history] == [
            ("registered", "candidate"),
            ("promoted", "active"),
            ("registered", "candidate"),
            ("retired", "retired"),
            ("promoted", "active"),
        ]
        assert history[-1] == (second, "promoted", "active", "teste de troca")

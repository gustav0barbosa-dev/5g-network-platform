"""Streaming contra batch, com Kafka e PostgreSQL de verdade e processos separados."""

import json
import subprocess
import sys
import time

import pytest
from platform_5g import ROOT, Platform, command, snapshot, wait_for

# Datas do dataset ficam no passado; o que importa para os testes e o volume e os quatro tipos de evento.
CONFIG = ROOT / "simulator" / "configs" / "mixed.yaml"


@pytest.fixture(scope="session")
def dataset(tmp_path_factory):
    folder = tmp_path_factory.mktemp("data") / "dataset"
    command("simulator", "network_simulator", "generate", "--config", str(CONFIG), "--output", str(folder))
    return folder


@pytest.fixture(scope="session")
def total(dataset) -> int:
    return json.loads((dataset / "manifest.json").read_text(encoding="utf-8"))["total_rows"]


@pytest.fixture(scope="session")
def artifact(dataset, tmp_path_factory):
    folder = tmp_path_factory.mktemp("artifact")
    detector, operational = str(folder / "detector"), str(folder / "operational")
    data = ("--dataset", str(dataset))
    command("analytics", "network_analytics", "train", *data, "--output", detector)
    command(
        *("analytics", "network_analytics", "train-classifier", "--artifact", detector),
        *(*data, "--output", operational),
    )
    return folder / "operational"


@pytest.fixture(scope="session")
def batch(dataset, artifact, tmp_path_factory) -> dict:
    """A resposta esperada: o mesmo dataset pelo caminho em lote."""
    folder = tmp_path_factory.mktemp("batch")
    with Platform(folder) as platform:
        api = ("--api-url", platform.api_url)
        command("simulator", "network_simulator", "publish", str(dataset), *api, "--create-cells")
        output = str(folder / "analysis")
        command(
            *("analytics", "network_analytics", "analyze", "--artifact", str(artifact)),
            *("--dataset", str(dataset), "--output", output),
        )
        command("analytics", "network_analytics", "publish", output, *api)
        result = snapshot(platform)
    assert len(result["anomalies"]) > 100 and len(result["incidents"]) > 50
    return result


def assert_same(found: dict, expected: dict) -> None:
    assert {name: len(rows) for name, rows in found.items()} == {
        name: len(rows) for name, rows in expected.items()
    }
    for name, rows in expected.items():
        different = [(a, b) for a, b in zip(found[name], rows, strict=True) if a != b]
        assert not different, f"{name}: {len(different)} diferentes; o primeiro par: {different[0]}"


def finished(platform: Platform, total: int):
    def check() -> bool:
        for worker in platform.workers:
            assert worker.alive(), f"{worker.name} caiu:\n{worker.text()[-3000:]}"
        return (
            platform.count("network_metrics") == total
            and platform.completed()
            and platform.lag(platform.metrics_consumer) == platform.lag(platform.analysis_consumer) == 0
        )

    return check


def test_repeated_late_and_out_of_order_equal_batch(dataset, artifact, batch, total, tmp_path):
    with Platform(tmp_path, artifact) as platform:
        for worker in platform.workers:
            worker.start()
        chaos = ("--duplicate", "0.05", "--delay", "0.05", "--delay-minutes", "10", "--out-of-order", "0.1")
        output = command(
            "simulator", *platform.stream_arguments(dataset, "--speed", "max", *chaos, "--chaos-seed", "7")
        )
        sent = int(output.split(" eventos confirmados")[0].split()[-1])
        assert sent > total * 1.04
        wait_for(finished(platform, total), 180, "o fim do processamento")
        assert_same(snapshot(platform), batch)

        for worker in platform.workers:
            worker.stop()
        assert platform.totals(platform.metrics_consumer) == {
            "accepted": total,
            "duplicated": sent - total,
            "rejected": 0,
        }
        assert platform.totals(platform.analysis_consumer)["rejected"] == 0
        expected = f"accepted={total}, duplicated={sent - total}, late=0, ignored=0"
        assert expected in platform.detector.text()

        # Parada limpa: os offsets do que foi gravado estao confirmados, e voltar nao refaz nada.
        assert [platform.lag(worker) for worker in platform.workers] == [0, 0, 0]


def test_killing_everything_midway_loses_and_repeats_nothing(dataset, artifact, batch, total, tmp_path):
    with Platform(tmp_path, artifact) as platform:
        for worker in platform.workers:
            worker.start()
        # 30 dias em cerca de 40 segundos: ha tempo para derrubar cada processo com dados em transito.
        simulator = subprocess.Popen(
            [sys.executable, "-m", *platform.stream_arguments(dataset, "--speed", "64800")],
            cwd=ROOT / "simulator",
        )
        wait_for(lambda: platform.count("network_metrics") > 1000, 60, "a chegada das métricas")
        kills = 0
        while simulator.poll() is None:
            worker = platform.workers[kills % len(platform.workers)]
            worker.kill()
            time.sleep(1)
            worker.start()
            kills += 1
            time.sleep(3)
        assert simulator.returncode == 0
        assert kills >= 6
        wait_for(finished(platform, total), 180, "o fim do processamento")
        assert_same(snapshot(platform), batch)
        assert platform.read(platform.metrics_dlq, 0) == []
        assert platform.read(platform.results_dlq, 0) == []


def test_invalid_messages_go_to_the_dead_letter_queue(dataset, tmp_path):
    with Platform(tmp_path) as platform:
        platform.metrics_consumer.start()
        platform.analysis_consumer.start()
        bad = [b"{", json.dumps({"event_id": "x", "cell_code": "SIM-001"}).encode()]
        platform.produce(platform.metrics, bad)
        platform.produce(platform.results, [b'{"type": "anomaly"}'])
        command("simulator", *platform.stream_arguments(dataset, "--speed", "max", "--hours", "6"))
        wait_for(lambda: platform.count("network_metrics") >= 700, 60, "a gravação dos válidos")

        found = platform.read(platform.metrics_dlq, len(bad))
        assert sorted(item["value"] for item in found) == sorted(message.decode() for message in bad)
        for item in found:
            assert item["topic"] == platform.metrics and item["reasons"][0]["code"] == "validation_error"
        (result,) = platform.read(platform.results_dlq, 1)
        assert result["reasons"][0]["field"] == "analysis"

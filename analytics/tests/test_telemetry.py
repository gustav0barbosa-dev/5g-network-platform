"""Logs em JSON, sinal de vida e metricas Prometheus do detector."""

import json
import logging
from types import SimpleNamespace

import httpx
import pytest
from prometheus_client import REGISTRY
from test_operational import trained  # noqa: F401

from network_analytics import live, telemetry
from network_analytics.errors import AnalyticsError
from network_analytics.operational import load_operational, model_version

API = "http://api/api/v1"


@pytest.fixture
def root_logging():
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


def test_json_logs_carry_extra_fields_and_exceptions(root_logging, capsys):
    telemetry.configure_logging("json")
    try:
        raise ValueError("ruim")
    except ValueError:
        logging.getLogger("network_analytics.x").exception("falhou %s", "aqui", extra={"run": "r1"})
    entry = json.loads(capsys.readouterr().err.strip())
    assert entry["message"] == "falhou aqui" and entry["level"] == "ERROR" and entry["run"] == "r1"
    assert entry["logger"] == "network_analytics.x" and "ValueError: ruim" in entry["exception"]


def test_log_format_comes_from_the_environment(root_logging, monkeypatch, capsys):
    monkeypatch.setenv("LOG_FORMAT", "text")
    telemetry.configure_logging()
    logging.getLogger("x").info("em texto")
    assert "INFO [x] em texto" in capsys.readouterr().err
    monkeypatch.setenv("LOG_FORMAT", "xml")
    with pytest.raises(AnalyticsError, match="LOG_FORMAT"):
        telemetry.configure_logging()


def test_heartbeat_is_throttled_and_warns_once(caplog):
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200 if len(sent) != 2 and len(sent) != 3 else 503, json={})

    with httpx.Client(base_url=API, transport=httpx.MockTransport(handler)) as client:
        beat = telemetry.Heartbeat(client, "detector", seconds=3600)
        beat({"runs": 1})
        beat({"runs": 2})  # dentro do intervalo: nao envia
        with caplog.at_level(logging.WARNING, logger="network_analytics.telemetry"):
            beat({"runs": 3}, force=True)
            beat({"runs": 4}, force=True)
        beat({"runs": 5}, force=True)
    assert [details["details"]["runs"] for _, details in sent] == [1, 3, 4, 5]
    assert {path for path, _ in sent} == {"/api/v1/workers/detector/heartbeat"}
    assert len({details["started_at"] for _, details in sent}) == 1
    assert caplog.text.count("Sinal de vida não enviado") == 1


class Consumer:
    def __init__(self, watermarks: dict[int, tuple[int, int]]) -> None:
        self.watermarks = watermarks

    def get_watermark_offsets(self, partition, timeout=None, cached=False):
        assert cached  # sem ir ao broker a cada volta do laco
        return self.watermarks[partition.partition]


def test_detector_metrics_lag_and_heartbeat(trained):  # noqa: F811
    operational = load_operational(trained[2])
    labels = telemetry.model_labels(model_version(operational))
    names = dict(zip(telemetry.MODEL, labels, strict=True))
    before = REGISTRY.get_sample_value("detector_measurements_total", names) or 0

    stats = live.InferenceStats(httpx.Client(base_url=API, transport=httpx.MockTransport(lambda _: None)))
    stats.add([(operational, 0.02, 40), (operational, 0.5, 60)])
    assert REGISTRY.get_sample_value("detector_measurements_total", names) == before + 100
    assert REGISTRY.get_sample_value("detector_inference_seconds_bucket", {**names, "le": "0.025"}) >= 1

    router = SimpleNamespace(
        operational=operational,
        runs={"a": 1, "b": 2},
        closed={"c": {}},
        partitions={0, 1, 2},
        offsets={0: 90},
    )
    beats = []
    consumer = Consumer({0: (0, 100), 1: (10, 25), 2: (-1001, -1001)})
    live._observe(router, consumer, "network-metrics", lambda details: beats.append(details))
    assert (
        REGISTRY.get_sample_value("detector_consumer_lag", {"topic": "network-metrics", "partition": "0"})
        == 10
    )
    # Sem nada lido ainda, conta desde o inicio do topico; sem o fim conhecido, a particao fica de fora.
    assert (
        REGISTRY.get_sample_value("detector_consumer_lag", {"topic": "network-metrics", "partition": "1"})
        == 15
    )
    assert REGISTRY.get_sample_value("detector_active_runs") == 2
    assert REGISTRY.get_sample_value("detector_model", names) == 1
    assert beats == [{"runs": 2, "closed": 1, "model": labels, "lag": 25}]

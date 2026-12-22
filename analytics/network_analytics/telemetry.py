"""Logs, sinal de vida e metricas Prometheus dos processos longos (stream e monitor).

LOG_FORMAT=json troca o log em texto por uma linha JSON por registro, como no backend.
"""

import json
import logging
import os
import time
from datetime import UTC, datetime

import httpx
from prometheus_client import Counter, Gauge, Histogram, start_http_server

from network_analytics.errors import AnalyticsError
from network_analytics.publisher import put_json

logger = logging.getLogger(__name__)

TEXT_FORMAT = "%(asctime)s %(levelname)s [%(name)s] %(message)s"
_STANDARD = set(vars(logging.makeLogRecord({}))) | {"message", "asctime"}
HEARTBEAT_SECONDS = 15

# Os mesmos rotulos das metricas do modelo no backend: nome, versao e inicio do SHA-256 do artefato.
MODEL = ["model", "version", "artifact"]
INFERENCE = Histogram(
    "detector_inference_seconds",
    "Tempo de um passo de avaliacao: features, pontuacao, alertas, classe, risco e explicacao",
    MODEL,
    # Um passo avalia o que chegou desde o anterior: milhares de medicoes quando o detector esta atrasado.
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60),
)
MEASUREMENTS = Counter("detector_measurements_total", "Medicoes avaliadas", MODEL)
ACTIVE_MODEL = Gauge("detector_model", "1 no artefato usado nas simulacoes que comecarem agora", MODEL)
ACTIVE_RUNS = Gauge("detector_active_runs", "Simulacoes em andamento no detector")
LAG = Gauge(
    "detector_consumer_lag", "Medicoes no topico ainda nao lidas pelo detector", ["topic", "partition"]
)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        entry.update({key: value for key, value in vars(record).items() if key not in _STANDARD})
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=str)


def configure_logging(log_format: str | None = None) -> None:
    log_format = log_format or os.environ.get("LOG_FORMAT", "text")
    if log_format not in ("text", "json"):
        raise AnalyticsError(f"LOG_FORMAT inválido: {log_format} (text ou json)")
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter() if log_format == "json" else logging.Formatter(TEXT_FORMAT))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)


def serve_metrics(port: int) -> None:
    if port:
        start_http_server(port)
        logger.info("Métricas em :%d/metrics", port)


def model_labels(model_version: dict) -> list[str]:
    return [model_version["name"], model_version["version"], model_version["artifact_sha256"][:12]]


class Heartbeat:
    """PUT /workers/{name}/heartbeat a cada `seconds`. Sem a API, avisa uma vez e segue."""

    def __init__(self, client: httpx.Client, name: str, seconds: float = HEARTBEAT_SECONDS) -> None:
        self._client, self._name, self._seconds = client, name, seconds
        self._started = datetime.now(UTC).isoformat()
        self._sent = float("-inf")
        self._failing = False

    def __call__(self, details: dict, *, force: bool = False) -> None:
        if not force and time.monotonic() - self._sent < self._seconds:
            return
        self._sent = time.monotonic()
        try:
            put_json(
                self._client,
                f"/workers/{self._name}/heartbeat",
                {"started_at": self._started, "details": details},
            )
        except AnalyticsError as exc:
            if not self._failing:
                logger.warning("Sinal de vida não enviado: %s", exc)
            self._failing = True
            return
        self._failing = False

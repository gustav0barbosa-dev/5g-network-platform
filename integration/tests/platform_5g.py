"""A plataforma inteira em processos locais, com banco e topicos proprios, para os testes a derrubarem."""

import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from pathlib import Path

import httpx
import psycopg
from confluent_kafka import Consumer, Producer, TopicPartition
from confluent_kafka.admin import AdminClient, NewTopic

ROOT = Path(__file__).parents[2]
SERVERS = os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "127.0.0.1:29092")
# Precisa poder criar bancos. Cada plataforma cria e apaga o proprio.
POSTGRES = os.environ.get(
    "INTEGRATION_POSTGRES_URL",
    "postgresql://network_intelligence:network_intelligence@127.0.0.1:5432/postgres",
)
PARTITIONS = 6
# Usuario de servico de cada plataforma, criado em __enter__. Os comandos herdam estas variaveis.
os.environ |= {"API_USER": "servico", "API_PASSWORD": "senha-de-integracao"}


def command(project: str, *arguments: str, env: dict[str, str] | None = None) -> str:
    """Roda um comando de um dos projetos ate o fim e devolve a saida."""
    result = subprocess.run(
        [sys.executable, "-m", *arguments],
        cwd=ROOT / project,
        env={**os.environ, **(env or {})},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"{arguments}\n{result.stdout}\n{result.stderr}"
    return result.stdout


def wait_for(condition: Callable[[], object], seconds: float, what: str) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, f"{what} não aconteceu em {seconds:.0f} s"
        time.sleep(0.2)


class Service:
    """Um processo da plataforma, que pode ser parado com calma, derrubado e iniciado de novo."""

    def __init__(self, name: str, project: str, arguments: list[str], env: dict[str, str], logs: Path):
        self.name, self.project, self.arguments, self.env = name, project, arguments, env
        self.log = logs / f"{name}.log"
        self.process: subprocess.Popen | None = None

    def start(self) -> None:
        with self.log.open("ab") as output:
            self.process = subprocess.Popen(
                [sys.executable, "-m", *self.arguments],
                cwd=ROOT / self.project,
                env={**os.environ, **self.env, "PYTHONUNBUFFERED": "1"},
                stdout=output,
                stderr=subprocess.STDOUT,
            )

    def kill(self) -> None:
        self.process.kill()
        self.process.wait()

    def stop(self) -> None:
        self.process.send_signal(signal.SIGTERM)
        assert self.process.wait(30) == 0, self.text()[-3000:]

    def alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def text(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace")


class Platform:
    def __init__(self, folder: Path, artifact: Path | None = None, artifacts: Path | None = None) -> None:
        """artifacts: pasta onde o detector procura a versao ativa, consultada a cada segundo."""
        folder.mkdir(parents=True, exist_ok=True)
        suffix = uuid.uuid4().hex[:8]
        self.folder = folder
        self.admin = AdminClient({"bootstrap.servers": SERVERS})
        self.database = f"integration_{suffix}"
        self.dsn = re.sub(r"/[^/]*$", f"/{self.database}", POSTGRES)
        self.metrics, self.results = f"it-{suffix}-metrics", f"it-{suffix}-results"
        self.metrics_dlq, self.results_dlq = f"{self.metrics}-dlq", f"{self.results}-dlq"
        self.group = f"it-{suffix}"
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self.api_url = f"http://127.0.0.1:{port}/api/v1"
        self.env = {
            "DATABASE_URL": self.dsn.replace("postgresql://", "postgresql+psycopg://"),
            "KAFKA_BOOTSTRAP_SERVERS": SERVERS,
            "KAFKA_METRICS_TOPIC": self.metrics,
            "KAFKA_METRICS_DLQ_TOPIC": self.metrics_dlq,
            "KAFKA_ANALYSIS_TOPIC": self.results,
            "KAFKA_ANALYSIS_DLQ_TOPIC": self.results_dlq,
            "KAFKA_GROUP_PREFIX": self.group,
        }

        def service(name: str, project: str, *arguments: str) -> Service:
            return Service(name, project, list(arguments), self.env, folder)

        self.api = service("api", "backend", "uvicorn", "app.main:app", "--port", str(port))
        self.metrics_consumer = service("metrics", "backend", "app.workers.metrics_consumer")
        self.analysis_consumer = service("analyses", "backend", "app.workers.analysis_consumer")
        self.detector = service(
            "detector",
            "analytics",
            "network_analytics",
            "stream",
            *("--artifact", str(artifact)),
            *("--api-url", self.api_url),
            *("--state", str(folder / "state")),
            *("--metrics-topic", self.metrics),
            *("--results-topic", self.results),
            *("--group", f"{self.group}-detector"),
            *(("--artifacts", str(artifacts), "--model-check-seconds", "1") if artifacts else ()),
        )
        self.workers = [self.metrics_consumer, self.analysis_consumer, self.detector]

    def __enter__(self) -> "Platform":
        with psycopg.connect(POSTGRES, autocommit=True) as connection:
            connection.execute(f'CREATE DATABASE "{self.database}"')
        topics = [NewTopic(self.metrics, PARTITIONS, 1), NewTopic(self.results, 3, 1)]
        topics += [NewTopic(name, 1, 1) for name in (self.metrics_dlq, self.results_dlq)]
        for future in self.admin.create_topics(topics).values():
            future.result(30)
        command("backend", "alembic", "upgrade", "head", env=self.env)
        user = ("create-user", os.environ["API_USER"], "--role", "operator")
        command("backend", "app.manage", *user, env={**self.env, "USER_PASSWORD": os.environ["API_PASSWORD"]})
        self.api.start()
        health = self.api_url.replace("/api/v1", "/health/ready")
        wait_for(lambda: _responds(health), 60, "a API responder")
        return self

    def __exit__(self, *_: object) -> None:
        for service in [*self.workers, self.api]:
            if service.alive():
                service.kill()
        names = [self.metrics, self.results, self.metrics_dlq, self.results_dlq]
        for future in self.admin.delete_topics(names).values():
            future.result(30)
        with psycopg.connect(POSTGRES, autocommit=True) as connection:
            connection.execute(f'DROP DATABASE "{self.database}" WITH (FORCE)')

    def stream_arguments(self, dataset: Path, *options: str) -> list[str]:
        return [
            *("network_simulator", "stream", str(dataset), "--create-cells"),
            *("--api-url", self.api_url, "--bootstrap-servers", SERVERS, "--topic", self.metrics),
            *options,
        ]

    def query(self, sql: str) -> list[tuple]:
        with psycopg.connect(self.dsn, options="-c timezone=utc") as connection:
            return connection.execute(sql).fetchall()

    def count(self, table: str) -> int:
        return self.query(f"SELECT count(*) FROM {table}")[0][0]

    def completed(self) -> bool:
        return self.query("SELECT status FROM analysis_runs") == [("completed",)]

    def lag(self, service: Service) -> int:
        """Mensagens ainda sem offset confirmado pelo grupo do servico."""
        topic = self.results if service is self.analysis_consumer else self.metrics
        consumer = Consumer({"bootstrap.servers": SERVERS, "group.id": f"{self.group}-{service.name}"})
        try:
            partitions = [
                TopicPartition(topic, p) for p in consumer.list_topics(topic).topics[topic].partitions
            ]
            ends = [consumer.get_watermark_offsets(partition, timeout=10)[1] for partition in partitions]
            done = [max(item.offset, 0) for item in consumer.committed(partitions, timeout=10)]
        finally:
            consumer.close()
        return sum(ends) - sum(done)

    def produce(self, topic: str, messages: list[bytes]) -> None:
        producer = Producer({"bootstrap.servers": SERVERS})
        for message in messages:
            producer.produce(topic, value=message, key=b"manual")
        assert producer.flush(30) == 0

    def read(self, topic: str, expected: int) -> list[dict]:
        consumer = Consumer(
            {"bootstrap.servers": SERVERS, "group.id": uuid.uuid4().hex, "auto.offset.reset": "earliest"}
        )
        consumer.subscribe([topic])
        found, deadline = [], time.monotonic() + 30
        while len(found) < expected and time.monotonic() < deadline:
            found += [m for m in consumer.consume(100, 1) if m.error() is None]
        found += [m for m in consumer.consume(100, 1) if m.error() is None]  # nada alem do esperado
        consumer.close()
        return [json.loads(message.value()) for message in found]

    def totals(self, service: Service) -> dict[str, int]:
        """Os totais do ultimo relatorio que o consumidor gravou no log."""
        line = service.text().rsplit("total desde o início: ", 1)[1].splitlines()[0]
        return {name: int(value) for name, value in (item.split("=") for item in line.split(", "))}


def _responds(url: str) -> bool:
    try:
        return httpx.get(url, timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


# Cada consulta troca ids de banco pela identidade natural: celula, regra e inicio da anomalia.
METRICS = """
    SELECT c.cell_code, m.event_id, m.timestamp, m.source, m.schema_version, m.simulation_run_id, m.rsrp,
           m.sinr, m.throughput_dl, m.throughput_ul, m.latency_ms, m.packet_loss, m.prb_utilization,
           m.active_connections, m.handover_success_rate, m.availability
    FROM network_metrics m JOIN cells c ON c.id = m.cell_id ORDER BY 1, 3
"""
ANOMALIES = """
    SELECT a.id, c.cell_code, a.rule, a.started_at, a.confirmed_at, a.ended_at, a.max_score
    FROM anomalies a JOIN cells c ON c.id = a.cell_id ORDER BY 2, 3, 4
"""
ASSESSMENTS = """
    SELECT anomaly_id, stage, assessed_at, classification, confidence, score, severity, deviation,
           affected_indicators, persistence, user_impact, spread
    FROM risk_assessments
"""
EXPLANATIONS = "SELECT anomaly_id, stage, method, factors, summary FROM explanations"
INCIDENTS = """
    SELECT i.id, c.cell_code, i.opened_at, i.classification, i.status, i.severity, i.risk_score, i.closed_at
    FROM incidents i JOIN cells c ON c.id = i.cell_id ORDER BY 2, 3
"""
MEMBERS = "SELECT incident_id, anomaly_id FROM incident_anomalies"
EVENTS = """
    SELECT incident_id, sequence, event_type, from_status, to_status, occurred_at, actor, details
    FROM incident_events ORDER BY incident_id, sequence
"""


def snapshot(platform: Platform) -> dict[str, list]:
    """Tudo o que a plataforma concluiu sobre a simulacao, em uma forma comparavel entre dois bancos."""
    anomalies = platform.query(ANOMALIES)
    name = {row[0]: tuple(str(value) for value in row[1:4]) for row in anomalies}
    incidents = platform.query(INCIDENTS)
    members, history = {}, {}
    for incident, anomaly in platform.query(MEMBERS):
        members.setdefault(incident, []).append(name[anomaly])
    for incident, *event, details in platform.query(EVENTS):
        details = {**details, "anomaly_id": name[uuid.UUID(details["anomaly_id"])]}
        history.setdefault(incident, []).append((*event, details))
    return {
        "metrics": platform.query(METRICS),
        "anomalies": [row[1:] for row in anomalies],
        "assessments": sorted((name[row[0]], *row[1:]) for row in platform.query(ASSESSMENTS)),
        "explanations": sorted(
            (name[row[0]], row[1], row[2], json.dumps(row[3], sort_keys=True), row[4])
            for row in platform.query(EXPLANATIONS)
        ),
        "incidents": [(*row[1:], sorted(members[row[0]]), history[row[0]]) for row in incidents],
    }

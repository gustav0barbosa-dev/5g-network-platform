import json
from datetime import datetime, timedelta

import httpx
import pytest
from confluent_kafka import KafkaError
from conftest import build
from test_publisher import BASE_URL, FakeApi

from network_simulator import cli
from network_simulator.dataset import write_dataset
from network_simulator.errors import SimulatorError
from network_simulator.publisher import load_dataset, register
from network_simulator.streaming import Chaos, Transmission, inject, load_injection, stream


class FakeProducer:
    """Guarda o que foi enviado; a entrega de verdade e coberta pela suite de integracao com Kafka."""

    def __init__(self, partitions: int = 3, fail_at: int | None = None) -> None:
        self.partitions, self.fail_at = partitions, fail_at
        self.messages: list[dict] = []
        self.pending: list = []

    def list_topics(self, topic, timeout):
        found = type("Topic", (), {"error": None, "partitions": dict.fromkeys(range(self.partitions))})
        return type("Metadata", (), {"topics": {topic: found}})

    def produce(self, topic, *, on_delivery, **message):
        failed = len(self.messages) == self.fail_at
        self.messages.append(message)
        self.pending.append((on_delivery, KafkaError(KafkaError._MSG_TIMED_OUT) if failed else None))

    def poll(self, timeout):
        for callback, error in self.pending:
            callback(error, None)
        self.pending = []

    def flush(self, timeout):
        self.poll(timeout)
        return 0

    def events(self) -> list[dict]:
        return [json.loads(message["value"]) for message in self.messages if "value" in message]


@pytest.fixture
def folder(raw, tmp_path):
    raw["disturbances"] = {"missing": {"fraction": 0.02}}
    write_dataset(build(raw), tmp_path / "dataset")
    return tmp_path / "dataset"


@pytest.fixture
def stored(folder):
    return load_dataset(folder)


def send(transmission, producer=None, **options):
    producer = producer or FakeProducer()
    stream(transmission, producer, report=lambda _: None, **options)
    return producer


def test_sends_every_row_once_in_time_order(stored):
    producer = send(Transmission(stored))
    events = producer.events()
    assert len(events) == stored.manifest["total_rows"]
    assert len({event["event_id"] for event in events}) == len(events)
    assert [e["timestamp"] for e in events] == sorted(e["timestamp"] for e in events)
    keys = {message["key"].decode() for message in producer.messages if "value" in message}
    assert keys == {"CELL-001", "CELL-002"}


def test_csv_and_parquet_send_the_same_events(raw, tmp_path, folder, stored):
    raw["disturbances"] = {"missing": {"fraction": 0.02}}
    write_dataset(build(raw), tmp_path / "csv", file_format="csv")
    from_csv = send(Transmission(load_dataset(tmp_path / "csv"))).events()
    assert from_csv == send(Transmission(stored)).events()


def test_end_mark_closes_every_partition(stored):
    marks = send(Transmission(stored), FakeProducer(partitions=4)).messages[-4:]
    assert sorted(mark["partition"] for mark in marks) == [0, 1, 2, 3]
    for mark in marks:
        assert "value" not in mark
        assert dict(mark["headers"]) == {
            "type": b"end-of-stream",
            "simulation_run_id": stored.manifest["simulation_run_id"].encode(),
        }


def test_undelivered_event_fails_without_the_end_mark(stored):
    producer = FakeProducer(fail_at=100)
    with pytest.raises(SimulatorError, match="não entregues"):
        send(Transmission(stored), producer)
    assert all("value" in message for message in producer.messages)


def test_speed_controls_the_wait(stored):
    waits = []
    send(Transmission(stored, hours=1), speed=60, sleep=waits.append)
    # Sem esperar de verdade, cada pausa e contada desde o inicio: 5, 10, ..., 55 minutos a 60x.
    assert waits == pytest.approx([5 * step for step in range(1, 12)], abs=0.5)
    send(Transmission(stored, hours=1), speed=None, sleep=lambda _: pytest.fail("não deveria esperar"))


def test_period(stored):
    start = datetime.fromisoformat("2026-01-05T12:00:00Z")
    events = send(Transmission(stored, start=start, hours=2)).events()
    assert min(e["timestamp"] for e in events) >= "2026-01-05T12:00:00Z"
    assert max(e["timestamp"] for e in events) < "2026-01-05T14:00:00Z"
    with pytest.raises(SimulatorError, match="Não há medições"):
        Transmission(stored, start=start + timedelta(days=30))


def test_chaos_is_reproducible_bounded_and_loses_nothing(stored):
    chaos = Chaos(duplicate=0.1, delay=0.05, delay_minutes=10, out_of_order=0.1, seed=3)
    events = send(Transmission(stored, chaos=chaos)).events()
    assert events == send(Transmission(stored, chaos=chaos)).events()
    total = stored.manifest["total_rows"]
    assert len({event["event_id"] for event in events}) == total
    assert len(events) - total == pytest.approx(total * 0.1, rel=0.3)
    latest, delays = {}, []
    for event in events:
        instant = datetime.fromisoformat(event["timestamp"])
        latest[event["cell_code"]] = max(latest.get(event["cell_code"], instant), instant)
        delays.append(latest[event["cell_code"]] - instant)
    assert max(delays) == timedelta(minutes=10)
    assert sum(delay > timedelta(0) for delay in delays) > total * 0.1


def test_delay_shorter_than_the_interval_is_refused(stored):
    with pytest.raises(SimulatorError, match="pelo menos um intervalo"):
        Transmission(stored, chaos=Chaos(delay=0.1, delay_minutes=4))


SCENARIO = """
scenario: ao-vivo
keep_events: {keep}
events:
  - cell_code: CELL-001
    event_type: interference
    severity: 0.9
    after_minutes: 60
    duration_minutes: 30
"""


def test_injection_changes_only_its_window(raw, tmp_path, stored):
    path = tmp_path / "scenario.yaml"
    path.write_text(SCENARIO.format(keep="true"), encoding="utf-8")
    start = datetime.fromisoformat("2026-01-05T12:00:00Z")
    base = build(raw | {"disturbances": {"missing": {"fraction": 0.02}}})
    changed = inject(base.config, load_injection(path), start)
    assert changed.run_id != base.run_id
    (event,) = changed.answer_key()
    assert (event["started_at"], event["ended_at"]) == ("2026-01-05T13:00:00Z", "2026-01-05T13:30:00Z")
    first, second = (next(dataset.metrics()).to_pylist() for dataset in (base, changed))
    different = [
        b["timestamp"].isoformat() for a, b in zip(first, second, strict=True) if a["sinr"] != b["sinr"]
    ]
    assert different[0] == "2026-01-05T13:00:00+00:00"
    assert different[-1] == "2026-01-05T13:25:00+00:00"


def test_injection_can_drop_the_base_events(raw, tmp_path):
    raw["events"] = {
        "random": [
            {
                "event_type": "outage",
                "count_per_cell": 2,
                "severity": {"min": 0.5, "max": 0.5},
                "duration_minutes": {"min": 60, "max": 60},
            }
        ]
    }
    base, path = build(raw), tmp_path / "scenario.yaml"
    for keep, expected in (("true", 5), ("false", 1)):
        path.write_text(SCENARIO.format(keep=keep), encoding="utf-8")
        assert len(inject(base.config, load_injection(path), base.config.start).answer_key()) == expected


@pytest.mark.parametrize("text", ["scenario: x\nevents: []", "events: 3", "{", "scenario: x"])
def test_invalid_scenario(tmp_path, text):
    path = tmp_path / "scenario.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(SimulatorError, match="inválido"):
        load_injection(path)


def test_register_sends_the_answer_key_and_no_metrics(stored):
    api = FakeApi()
    client = httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(api))
    register(stored, client, create_cells=True, report=lambda _: None)
    assert list(api.simulations) == [stored.manifest["simulation_run_id"]]
    assert not api.files and "POST /ingestions" not in api.calls


def test_stream_command(folder, tmp_path, monkeypatch, capsys):
    api, producer = FakeApi(), FakeProducer()
    client = httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(api))
    monkeypatch.setattr(cli, "_client", lambda _: client)
    monkeypatch.setattr(cli, "make_producer", lambda _: producer)
    scenario = tmp_path / "scenario.yaml"
    scenario.write_text(SCENARIO.format(keep="true"), encoding="utf-8")
    command = ["stream", str(folder), "--api-url", BASE_URL, "--create-cells", "--speed", "max"]
    command += ["--scenario", str(scenario)]
    assert cli.main(command) == 1
    assert "--output" in capsys.readouterr().err
    command += ["--output", str(tmp_path / "live")]
    assert cli.main(command) == 0
    (run,) = api.simulations.values()
    assert run["scenario"] == "ao-vivo" and len(run["events"]) == 1
    assert {event["simulation_run_id"] for event in producer.events()} == {run["id"]}


@pytest.mark.parametrize("value", ["0x", "rapido", "-1", "nan"])
def test_invalid_speed(folder, value):
    with pytest.raises(SystemExit):
        cli.main(["stream", str(folder), "--api-url", BASE_URL, f"--speed={value}"])

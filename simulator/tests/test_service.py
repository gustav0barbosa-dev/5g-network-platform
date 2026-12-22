import json
import threading
from datetime import datetime

import httpx
import pytest
from conftest import build, series
from test_publisher import BASE_URL, FakeApi
from test_streaming import FakeProducer

from network_simulator.service import LiveRun, Service, Start, live_config

START = datetime.fromisoformat("2026-02-09T08:00:00-03:00")
SESSION = "5f0c1d2e-0000-4000-8000-000000000001"


class LiveApi(FakeApi):
    """A API com as sessoes e o gabarito que cresce."""

    def __init__(self) -> None:
        super().__init__()
        self.progress: list[dict] = []
        self.injected: list[dict] = []
        self.closed = False
        self.down = False

    def __call__(self, request):
        path = request.url.path.removeprefix("/api/v1")
        if self.down:
            raise httpx.ConnectError("fora do ar")
        if path.endswith("/progress"):
            body = json.loads(request.read())
            if self.closed:
                return httpx.Response(409, json={"error": {"message": "A simulação já terminou (FAILED)"}})
            self.progress.append(body | {"session": path.split("/")[2]})
            return httpx.Response(200, json={})
        if path.startswith("/simulations/") and path.endswith("/events"):
            self.injected += json.loads(request.read())["events"]
            return httpx.Response(200, json={"created": 1})
        return super().__call__(request)


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


@pytest.fixture
def setup(raw):
    raw["disturbances"] = {"missing": {"fraction": 0.02}}
    api, producer, clock = LiveApi(), FakeProducer(), Clock()
    client = httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(api))
    return Service(build(raw).config, START, client, producer, clock=clock), api, producer, clock


def send(service, kind, session=SESSION, **content):
    service.handle(json.dumps({"type": kind, "session_id": session, **content}).encode())


def start(service, session=SESSION, **changes):
    send(service, "start", session, **{"name": "Teste", "speed": 60, "hours": 2} | changes)


def advance(service, clock, steps):
    """Um intervalo de 5 minutos a 60x dura 5 segundos."""
    for _ in range(steps):
        clock.now += 5
        service.tick()


INJECTION = {"cell_code": "CELL-001", "event_type": "interference", "severity": 0.9, "duration_minutes": 30}


def test_runs_at_the_chosen_pace_until_the_end(setup):
    service, api, producer, clock = setup
    start(service)
    (run,) = api.simulations.values()
    assert run["events"] == [] and run["scenario"] == f"Teste ({SESSION[:8]})"
    assert api.progress[-1]["simulation_run_id"] == run["id"]
    assert api.progress[-1]["cell_codes"] == ["CELL-001", "CELL-002"]
    service.tick()
    assert {event["timestamp"] for event in producer.events()} == {"2026-02-09T11:00:00Z"}
    clock.now += 4.9
    service.tick()
    assert len({event["timestamp"] for event in producer.events()}) == 1
    advance(service, clock, 23)
    assert service.session is None and len({e["timestamp"] for e in producer.events()}) == 24
    assert api.progress[-1]["status"] == "COMPLETED"
    assert api.progress[-1]["sent"] == len(producer.events())
    assert api.progress[-1]["data_time"] == "2026-02-09T12:55:00Z"
    marks = [message for message in producer.messages if "value" not in message]
    assert sorted(mark["partition"] for mark in marks) == [0, 1, 2]
    assert dict(marks[0]["headers"])["simulation_run_id"] == run["id"].encode()


def test_injection_changes_only_what_was_not_sent(setup, raw):
    service, api, producer, clock = setup
    start(service)
    service.tick()
    advance(service, clock, 5)
    send(service, "inject", **INJECTION)
    advance(service, clock, 20)
    (event,) = api.injected
    assert (event["started_at"], event["ended_at"]) == ("2026-02-09T11:30:00Z", "2026-02-09T12:00:00Z")
    messages = [item.get("message") for item in api.progress]
    assert "Injetado: interferência em CELL-001 a partir de 09/02/2026 08:30" in messages

    # A mesma sessao sem a injecao: mesmos ids, e valores diferentes so na janela e na celula.
    command = Start(type="start", session_id=SESSION, name="Teste", speed=60, hours=2)
    clean, rows = LiveRun(live_config(service.base, START, command), 2), []
    while not clean.finished:
        rows += clean.take()
    sent = producer.events()
    assert [item["event_id"] for item in sent] == [item["event_id"] for item in rows]
    changed = {(a["cell_code"], a["timestamp"]) for a, b in zip(sent, rows, strict=True) if a != b}
    assert changed and {code for code, _ in changed} == {"CELL-001"}
    instants = sorted(instant for _, instant in changed)
    assert instants[0] == event["started_at"] and instants[-1] < event["ended_at"]


def test_two_injections_and_a_refused_overlap(setup):
    service, api, _, clock = setup
    start(service)
    service.tick()
    send(service, "inject", **INJECTION)
    send(service, "inject", **INJECTION | {"cell_code": "CELL-002"})
    assert len(api.injected) == 2 and len({event["id"] for event in api.injected}) == 2
    send(service, "inject", **INJECTION)
    assert len(api.injected) == 2
    assert "sobrepostos" in api.progress[-1]["message"] and service.session is not None
    advance(service, clock, 22)
    send(service, "inject", **INJECTION)
    assert "não há tempo" in api.progress[-1]["message"]


def test_injection_with_the_api_down_changes_nothing(setup):
    service, api, producer, clock = setup
    start(service)
    service.tick()
    before = service.session.run.dataset
    api.down = True
    send(service, "inject", **INJECTION)
    advance(service, clock, 3)  # e os dados continuam
    assert service.session.run.dataset is before
    assert len({event["timestamp"] for event in producer.events()}) == 4


def test_stop(setup):
    service, api, producer, clock = setup
    start(service)
    service.tick()
    send(service, "stop", "outra")
    assert api.progress[-1] == {"status": "STOPPED", "session": "outra"} and service.session
    send(service, "stop")
    assert api.progress[-1]["status"] == "STOPPED" and service.session is None
    assert "value" not in producer.messages[-1]


def test_repeated_start_and_replacement(setup):
    service, api, _, _ = setup
    start(service)
    first = service.session
    start(service)
    assert service.session is first
    start(service, "outra-sessao")
    assert service.session is not first and len(api.simulations) == 2
    assert {"status": "FAILED", "session": SESSION}.items() <= api.progress[-3].items()


def test_closed_session_stops_the_transmission(setup):
    service, api, producer, clock = setup
    start(service)
    api.closed = True
    advance(service, clock, 1)
    assert service.session is None and "value" not in producer.messages[-1]
    start(service, "antiga")  # comando antigo relido do topico
    assert service.session is None


def test_undelivered_measurement_fails_the_session(setup):
    service, api, producer, clock = setup
    producer.fail_at = 1
    start(service)
    advance(service, clock, 1)
    assert service.session is None
    assert api.progress[-1]["status"] == "FAILED" and "não entregues" in api.progress[-1]["message"]


@pytest.mark.parametrize("value", [b"", b"{", b"[]", b'{"type": "x"}', b'{"type": "start"}', None])
def test_invalid_commands_are_ignored(setup, value):
    service, api, _, _ = setup
    service.handle(value)
    assert service.session is None and api.calls == []


def test_shutdown_reports_and_closes(setup):
    service, api, _, _ = setup
    stopping = threading.Event()

    class Consumer:
        sent = False

        def poll(self, timeout):
            if self.sent:
                stopping.set()
                return None
            self.sent = True
            content = {"type": "start", "session_id": SESSION, "name": "Teste", "speed": 60, "hours": 2}
            return type("M", (), {"error": lambda _: None, "value": lambda _: json.dumps(content).encode()})()

    service.run(Consumer(), stopping)
    assert api.progress[-1]["status"] == "FAILED" and "encerrado" in api.progress[-1]["message"]


def test_identity_keeps_ids(raw):
    base = build(raw)
    same = type(base)(base.config, identity=base.run_id)
    assert same.run_id == base.run_id
    first, second = series(base), series(same)
    assert all((first[c][n] == second[c][n]).all() for c in first for n in ("rsrp", "latency_ms"))

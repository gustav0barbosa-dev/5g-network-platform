import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from analysis_payload import START, analysis, anomaly, iso
from sqlalchemy import func, select, text, update
from test_incidents import network, registered  # noqa: F401

from app.core.errors import ServiceUnavailableError
from app.infrastructure.messaging import get_command_sender
from app.main import app
from app.modules.live.events import OVERLAP, ChangeFeed, event_stream
from app.modules.live.models import SimulationSession

URL = "/api/v1/simulation-sessions"


@pytest.fixture
def commands(client):
    sent = []
    app.dependency_overrides[get_command_sender] = lambda: lambda key, content: sent.append((key, content))
    return sent


@pytest.fixture
def running(client, commands, network):  # noqa: F811
    """Sessao que o simulador ja assumiu."""
    created = client.post(URL, json={"speed": 120, "hours": 6})
    assert created.status_code == 201, created.text
    url = f"{URL}/{created.json()['id']}"
    report = {"status": "RUNNING", "simulation_run_id": network[0], "cell_codes": network[1]}
    assert client.put(f"{url}/progress", json=report).status_code == 200
    return url


def test_start_sends_the_command_after_recording(client, commands):
    body = client.post(URL, json={"name": "Teste", "speed": 60, "hours": 2}).json()
    assert (body["status"], body["requested_by"], body["responding"]) == ("REQUESTED", "operadora", True)
    expected = {"type": "start", "session_id": body["id"], "name": "Teste", "speed": 60, "hours": 2}
    assert commands == [(body["id"], expected)]
    assert client.get(URL).json() == [client.get(f"{URL}/{body['id']}").json()]


def test_only_one_active_session(client, commands):
    first = client.post(URL, json={}).json()
    refused = client.post(URL, json={})
    assert refused.status_code == 409 and "em andamento" in refused.json()["error"]["message"]
    assert len(commands) == 1
    client.put(f"{URL}/{first['id']}/progress", json={"status": "COMPLETED"})
    assert client.post(URL, json={}).status_code == 201


def age(session, seconds):
    # now() e fixo dentro da transacao do teste: envelhecer a linha faz o papel do relogio.
    session.execute(update(SimulationSession).values(updated_at=func.now() - timedelta(seconds=seconds)))
    session.commit()


def test_silent_simulator_does_not_block_the_next_session(client, commands, session):
    first = client.post(URL, json={}).json()
    age(session, 20)
    assert client.get(f"{URL}/{first['id']}").json()["responding"] is True
    assert client.post(URL, json={}).status_code == 409
    age(session, 31)
    assert client.get(f"{URL}/{first['id']}").json()["responding"] is False
    assert client.post(URL, json={}).status_code == 201
    lost = client.get(f"{URL}/{first['id']}").json()
    assert lost["status"] == "FAILED" and "parou de responder" in lost["message"]
    # O simulador volta e quer continuar: precisa ouvir que nao pode.
    assert client.put(f"{URL}/{first['id']}/progress", json={"status": "RUNNING"}).status_code == 409


def test_kafka_down_fails_the_session(client, commands):
    def broken(key, content):
        raise ServiceUnavailableError("O Kafka não confirmou o comando")

    app.dependency_overrides[get_command_sender] = lambda: broken
    assert client.post(URL, json={}).status_code == 503
    (failed,) = client.get(URL).json()
    assert failed["status"] == "FAILED" and "Kafka" in failed["message"]


INJECTION = {"cell_code": "CELL-B01", "event_type": "congestion", "severity": 0.8, "duration_minutes": 60}


def test_injection(client, commands, running):
    assert client.post(f"{running}/injections", json=INJECTION).status_code == 202
    assert commands[-1][1] == {"type": "inject", "session_id": running.split("/")[-1], **INJECTION}
    for bad in ({"cell_code": "CELL-999"}, {"severity": 0}, {"duration_minutes": 5}, {"event_type": "x"}):
        assert client.post(f"{running}/injections", json=INJECTION | bad).status_code == 422, bad
    client.put(f"{running}/progress", json={"status": "STOPPED"})
    assert client.post(f"{running}/injections", json=INJECTION).status_code == 409


def test_stop_and_final_progress(client, commands, running):
    assert client.post(f"{running}/stop").json()["status"] == "STOPPING"
    assert commands[-1][1]["type"] == "stop"
    late = {"status": "RUNNING", "sent": 40, "data_time": "2026-01-05T01:00:00Z"}
    assert client.put(f"{running}/progress", json=late).json()["status"] == "STOPPING"
    done = client.put(f"{running}/progress", json={"status": "STOPPED"}).json()
    assert (done["status"], done["sent"], done["data_time"]) == ("STOPPED", 40, "2026-01-05T01:00:00Z")
    assert client.put(f"{running}/progress", json={"status": "STOPPED"}).status_code == 200
    assert client.post(f"{running}/stop").status_code == 409


def test_progress_validation(client, running):
    unknown = {"status": "RUNNING", "simulation_run_id": str(uuid.uuid4())}
    assert client.put(f"{running}/progress", json=unknown).status_code == 404
    assert client.put(f"{running}/progress", json={"status": "REQUESTED"}).status_code == 422
    assert client.put(f"{URL}/{uuid.uuid4()}/progress", json={"status": "RUNNING"}).status_code == 404


def injected(cell="CELL-B01", start=60, end=120, **changes):
    return {
        "id": str(uuid.uuid4()),
        "cell_code": cell,
        "event_type": "congestion",
        "severity": 0.8,
        "started_at": iso(START + timedelta(minutes=start)),
        "ended_at": iso(START + timedelta(minutes=end)),
        **changes,
    }


def test_append_events_to_the_answer_key(client, network):  # noqa: F811
    url = f"/api/v1/simulations/{network[0]}/events"
    event = injected()
    assert client.post(url, json={"events": [event]}).json() == {"created": 1}
    assert client.post(url, json={"events": [event]}).json() == {"created": 0}
    assert [item["id"] for item in client.get(url).json()] == [event["id"]]
    assert client.post(url, json={"events": [event | {"severity": 0.1}]}).status_code == 409
    assert client.post(url, json={"events": [injected("CELL-NAO")]}).status_code == 404
    assert client.post(url, json={"events": [injected(end=60 * 25)]}).status_code == 422


def test_feed_sends_each_change_once(client, session, network):  # noqa: F811
    now = session.scalar(select(func.now()))
    feed = ChangeFeed(now - timedelta(seconds=1))
    assert feed.poll(session) == []
    body = analysis(network[0], [anomaly("CELL-B01", 60, 90, "congestion", "congestion", level=0.8)])
    assert client.post("/api/v1/analyses", json=body).status_code == 201
    found = feed.poll(session)
    assert sorted(name for name, _ in found) == ["alert", "alert", "incident"]
    incident = next(content for name, content in found if name == "incident")
    assert incident["cell_code"] == "CELL-B01" and incident["is_new"] is True
    assert feed.poll(session) == []
    # Gravacao que comecou antes da consulta anterior e so terminou agora.
    session.execute(
        text("UPDATE incidents SET status = 'ACKNOWLEDGED', updated_at = now() - interval '0.5 seconds'")
    )
    ((name, content),) = feed.poll(session)
    assert (name, content["status"]) == ("incident", "ACKNOWLEDGED")
    assert ChangeFeed(now + OVERLAP).poll(session) == []


def test_event_stream_until_the_token_expires(session):
    class Same:
        def __enter__(self):
            return session

        def __exit__(self, *_):
            return None

    async def read():
        expires = datetime.now(UTC) + timedelta(seconds=0.2)
        return [part async for part in event_stream(Same, expires, poll_seconds=0.05)]

    first = asyncio.run(read())[0]
    name, data = first.strip().split("\n")
    assert name == "event: ready" and json.loads(data.removeprefix("data: ")) == {}

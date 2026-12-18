import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError

from app.modules.simulations.models import SimulationEvent, SimulationRun

URL = "/api/v1/simulations"


@pytest.fixture(autouse=True)
def cells(client, cell_payload) -> list[dict]:
    return [
        client.post("/api/v1/cells", json={**cell_payload, "cell_code": code}).json()
        for code in ("CELL-001", "CELL-002")
    ]


def event(**values) -> dict:
    return {
        "id": str(uuid.uuid4()),
        "cell_code": "CELL-001",
        "event_type": "congestion",
        "severity": 0.5,
        "started_at": "2026-01-05T10:00:00Z",
        "ended_at": "2026-01-05T11:00:00Z",
        **values,
    }


@pytest.fixture
def payload() -> dict:
    return {
        "id": str(uuid.uuid4()),
        "scenario": "teste",
        "parameters": {"seed": 42, "config": {"ratio": 0.1, "big": 1e20, "names": ["á", None]}},
        "started_at": "2026-01-05T00:00:00Z",
        "finished_at": "2026-01-06T00:00:00Z",
        "events": [event(), event(cell_code="CELL-002", event_type="outage", severity=1)],
    }


def saved(session) -> tuple[int, int]:
    return tuple(
        session.scalar(select(func.count()).select_from(model)) for model in (SimulationRun, SimulationEvent)
    )


def error(response, status: int) -> dict:
    assert response.status_code == status, response.text
    return response.json()["error"]


def test_create_and_read_back(client, payload, cells):
    response = client.post(URL, json=payload)
    assert response.status_code == 201, response.text
    body = response.json()
    assert {key: body[key] for key in payload if key != "events"} == {
        key: value for key, value in payload.items() if key != "events"
    }
    assert client.get(f"{URL}/{payload['id']}").json() == body

    events = client.get(f"{URL}/{payload['id']}/events").json()
    cell_ids = {cell["cell_code"]: cell["id"] for cell in cells}
    expected = [{**item, "cell_id": cell_ids[item["cell_code"]]} for item in payload["events"]]
    assert sorted(events, key=lambda e: e["id"]) == sorted(expected, key=lambda e: e["id"])


def test_simulation_without_events(client, payload):
    assert client.post(URL, json={**payload, "events": []}).status_code == 201


def test_same_content_is_200_and_does_not_duplicate(client, payload, session):
    first = client.post(URL, json=payload).json()
    # Mesmo conteudo escrito de outra forma: ordem dos eventos e das chaves, e fuso.
    same = {
        **payload,
        "started_at": "2026-01-04T21:00:00-03:00",
        "parameters": dict(reversed(payload["parameters"].items())),
        "events": payload["events"][::-1],
    }
    response = client.post(URL, json=same)
    assert response.status_code == 200
    assert response.json() == first
    assert saved(session) == (1, 2)


@pytest.mark.parametrize(
    "change",
    [
        lambda p: p.update(scenario="outro"),
        lambda p: p.update(parameters={}),
        lambda p: p.update(started_at="2026-01-04T00:00:00Z"),
        lambda p: p.update(finished_at="2026-01-07T00:00:00Z"),
        lambda p: p["events"].pop(),
        lambda p: p["events"].append(event()),
        lambda p: p["events"][0].update(severity=0.6),
        lambda p: p["events"][0].update(cell_code="CELL-002"),
        lambda p: p["events"][0].update(ended_at="2026-01-05T12:00:00Z"),
        lambda p: p["events"][0].update(event_type="interference"),
    ],
)
def test_same_id_with_different_content_is_409(client, payload, session, change):
    client.post(URL, json=payload)
    before = client.get(f"{URL}/{payload['id']}/events").json()
    change(payload)
    assert error(client.post(URL, json=payload), 409)["code"] == "conflict"
    assert saved(session) == (1, 2)
    assert client.get(f"{URL}/{payload['id']}/events").json() == before


def test_event_id_of_another_simulation_is_409_and_saves_nothing(client, payload, session):
    client.post(URL, json=payload)
    other = {**payload, "id": str(uuid.uuid4()), "events": [event(), payload["events"][0]]}
    assert "outra simulação" in error(client.post(URL, json=other), 409)["message"]
    assert saved(session) == (1, 2)


def test_unknown_cells_are_listed_and_nothing_is_saved(client, payload, session):
    payload["events"] += [event(cell_code="CELL-999"), event(cell_code="CELL-998")]
    message = error(client.post(URL, json=payload), 404)["message"]
    assert "CELL-998, CELL-999" in message
    assert "CELL-001" not in message
    assert saved(session) == (0, 0)


REPEATED = str(uuid.uuid4())


@pytest.mark.parametrize(
    "change",
    [
        lambda p: p["events"].append(event(started_at="2026-01-04T23:59:00Z")),
        lambda p: p["events"].append(event(ended_at="2026-01-06T00:00:01Z")),
        lambda p: p.update(events=[event(id=REPEATED), event(id=REPEATED)]),
        lambda p: p["events"].append(event(ended_at="2026-01-05T10:00:00Z")),
        lambda p: p["events"].append(event(severity=0)),
        lambda p: p["events"].append(event(severity=1.01)),
        lambda p: p["events"].append(event(event_type="desconhecido")),
        lambda p: p["events"].append(event(started_at="2026-01-05T10:00:00")),
        lambda p: p["events"].append(event(started_at=1767600000)),
        lambda p: p["events"].append(event(extra=1)),
        lambda p: p.update(started_at="2026-01-05T00:00:00"),
        lambda p: p.update(started_at=1767571200),
        lambda p: p.update(started_at="20260105"),
        lambda p: p.update(finished_at="2026-01-05T00:00:00Z", events=[]),
        lambda p: p.update(finished_at=None),
        lambda p: p.update(scenario=""),
        lambda p: p.update(scenario="a\x00b"),
        lambda p: p.update(parameters={"a": ["\x00"]}),
        lambda p: p.update(extra=1),
        lambda p: p.pop("events"),
    ],
)
def test_invalid_payload_is_422_and_saves_nothing(client, payload, session, change):
    change(payload)
    assert error(client.post(URL, json=payload), 422)["code"] == "validation_error"
    assert saved(session) == (0, 0)


@pytest.mark.parametrize("value", [b"NaN", b"1e999", rb'"\ud800"'])
def test_json_that_the_database_cannot_store_is_422(client, payload, session, value):
    content = client.build_request("POST", URL, json=payload).content.replace(b"0.1", value)
    response = client.post(URL, content=content, headers={"content-type": "application/json"})
    assert error(response, 422)["code"] == "validation_error"
    assert saved(session) == (0, 0)


def test_event_limit(client, payload, session):
    payload["events"] = [event() for _ in range(10_001)]
    error(client.post(URL, json=payload), 422)
    assert saved(session) == (0, 0)
    payload["events"].pop()
    assert client.post(URL, json=payload).status_code == 201
    assert saved(session) == (1, 10_000)


def test_failure_while_saving_events_undoes_the_run(client, payload, session):
    # Falha real do banco; a transacao do teste desfaz a restricao.
    session.execute(text("ALTER TABLE simulation_events ADD CONSTRAINT falha CHECK (severity <> 0.5)"))
    session.commit()
    error(client.post(URL, json=payload), 500)
    assert saved(session) == (0, 0)


def test_lists_are_ordered_and_paginated(client, payload, session):
    ids = []
    for day in range(3):
        ids.append(str(uuid.uuid4()))
        assert client.post(URL, json={**payload, "id": ids[-1], "events": []}).status_code == 201
        # now() e constante na transacao do teste: as datas precisam ser definidas aqui.
        session.execute(
            update(SimulationRun)
            .where(SimulationRun.id == uuid.UUID(ids[-1]))
            .values(created_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=day))
        )
    session.commit()
    assert [item["id"] for item in client.get(URL).json()] == ids[::-1]
    assert [item["id"] for item in client.get(URL, params={"limit": 1, "offset": 1}).json()] == [ids[1]]

    payload["events"] = [
        event(started_at=f"2026-01-05T0{hour}:00:00Z", ended_at=f"2026-01-05T0{hour}:30:00Z")
        for hour in (3, 1, 2)
    ]
    client.post(URL, json=payload)
    page = client.get(f"{URL}/{payload['id']}/events", params={"limit": 2, "offset": 1}).json()
    assert [item["started_at"] for item in page] == ["2026-01-05T02:00:00Z", "2026-01-05T03:00:00Z"]


@pytest.mark.parametrize("suffix", ["", "/events"])
def test_unknown_simulation_is_404(client, suffix):
    assert error(client.get(f"{URL}/{uuid.uuid4()}{suffix}"), 404)["code"] == "not_found"


def test_delete_cell_with_simulation_events_is_409(client, payload, cells):
    client.post(URL, json=payload)
    message = error(client.delete(f"/api/v1/cells/{cells[0]['id']}"), 409)["message"]
    assert "eventos de simulação" in message


def test_deleting_the_run_deletes_its_events(client, payload, session):
    client.post(URL, json=payload)
    session.execute(SimulationRun.__table__.delete())
    assert saved(session) == (0, 0)


@pytest.mark.parametrize(
    ("values", "constraint"),
    [
        ({"severity": 0}, "severity_range"),
        ({"severity": 1.01}, "severity_range"),
        ({"ended_at": datetime(2026, 1, 5, tzinfo=UTC)}, "period"),
    ],
)
def test_database_checks(client, payload, cells, session, values, constraint):
    client.post(URL, json={**payload, "events": []})
    row = {
        "simulation_run_id": uuid.UUID(payload["id"]),
        "cell_id": uuid.UUID(cells[0]["id"]),
        "event_type": "outage",
        "severity": 1,
        "started_at": datetime(2026, 1, 5, tzinfo=UTC),
        "ended_at": datetime(2026, 1, 6, tzinfo=UTC),
    }
    with pytest.raises(IntegrityError, match=f"ck_simulation_events_{constraint}"), session.begin_nested():
        session.add(SimulationEvent(**{**row, **values}))

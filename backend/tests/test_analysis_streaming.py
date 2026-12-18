import copy
import random
from datetime import datetime, timedelta

import pytest
from analysis_payload import analysis, anomaly, iso
from pydantic import ValidationError
from sqlalchemy import delete, func, select
from test_analyses import counts, network  # noqa: F401

from app.core.errors import ConflictError, NotFoundError
from app.modules.analyses.models import AnalysisRun, Anomaly
from app.modules.analyses.schemas import AnalysisResult
from app.modules.analyses.streaming import register_result
from app.modules.incidents.models import Incident

CLASSES = ("congestion", "interference", "backhaul_degradation", "normal_variation")


def send(session, document, item=None, *, completed=False) -> bool:
    message = {
        "type": "completed" if completed else "anomaly",
        "analysis": {**document, "anomalies": [item] if item else []},
    }
    return register_result(session, AnalysisResult.model_validate(message))


def steps(anomalies: list[dict]) -> list[dict]:
    """Os passos que o detector emite: em cada avaliacao, so o que se sabe ate ela."""
    result = []
    for item in anomalies:
        partial = copy.deepcopy(item)
        partial["assessments"] = partial["assessments"][:1]
        partial["explanations"] = [e for e in item["explanations"] if e["stage"] == "confirmation"]
        confirmed = datetime.fromisoformat(item["confirmed_at"])
        partial["ended_at"] = iso(confirmed + timedelta(minutes=5))
        result.append((item["confirmed_at"], item["started_at"], 0, partial))
        # Sem avaliacao final, o ultimo passo so informa ate onde a anomalia foi.
        when = item["assessments"][-1]["assessed_at"] if len(item["assessments"]) == 2 else "9999"
        result.append((when, item["started_at"], 1, item))
    return [step for *_, step in sorted(result, key=lambda entry: entry[:3])]


def snapshot(client, analysis_id) -> list[dict]:
    """Incidentes com anomalias e historico, sem ids de banco nem datas de criacao."""
    found = []
    for incident in client.get(f"/api/v1/incidents?analysis_run_id={analysis_id}&limit=500").json():
        detail = client.get(f"/api/v1/incidents/{incident['id']}").json()
        names = ("cell_code", "classification", "status", "severity", "risk_score", "opened_at", "closed_at")
        found.append(
            {
                **{name: detail[name] for name in names},
                "anomalies": [
                    {k: v for k, v in item.items() if k not in ("analysis_run_id", "incident_id")}
                    for item in detail["anomalies"]
                ],
                "events": [{k: v for k, v in event.items() if k != "id"} for event in detail["events"]],
            }
        )
    return sorted(found, key=lambda item: (item["cell_code"], item["opened_at"]))


def random_anomalies(rng: random.Random, codes: list[str]) -> list[dict]:
    """Alertas do detector em sequencia e quedas que podem se sobrepor a eles, como nos dados reais."""
    result = []
    for code in codes:
        for rule in ("lof", "outage"):
            minute = rng.randrange(0, 60, 5) + (2 if rule == "outage" else 0)
            while minute < 1200:
                end = minute + rng.randrange(10, 90, 5)
                first, last = rng.choices(CLASSES, k=2)
                if rule == "outage":
                    first = last = "outage"
                level = rng.choice((0.1, 0.24, 0.3, 0.5, 0.8))
                final = None if end > 1150 else last
                result.append(anomaly(code, minute, end, first, final, rule=rule, level=level))
                minute = end + rng.randrange(20, 240 if rule == "lof" else 500, 5)
    return result


@pytest.mark.parametrize("seed", range(12))
def test_step_by_step_equals_the_whole_analysis(client, session, network, seed):  # noqa: F811
    simulation_id, codes = network
    anomalies = random_anomalies(random.Random(seed), codes)
    whole = analysis(simulation_id, anomalies)
    assert client.post("/api/v1/analyses", json=whole).status_code == 201
    expected = snapshot(client, whole["id"])
    assert expected
    before = counts(session)
    session.execute(delete(AnalysisRun))
    session.expire_all()

    stream = analysis(simulation_id, [])
    for step in steps(anomalies):
        send(session, stream, step)
    assert snapshot(client, stream["id"]) == expected
    assert counts(session) == before


def test_repeating_everything_changes_nothing(client, session, network):  # noqa: F811
    simulation_id, codes = network
    stream = analysis(simulation_id, [])
    sequence = steps(random_anomalies(random.Random(1), codes))
    for step in sequence:
        send(session, stream, step)
    assert send(session, stream, completed=True)
    before, totals = snapshot(client, stream["id"]), counts(session)
    assert not any([send(session, stream, step) for step in sequence])
    assert not send(session, stream, completed=True)
    assert snapshot(client, stream["id"]) == before and counts(session) == totals


def test_status_follows_the_transmission(client, session, network):  # noqa: F811
    simulation_id, (code, _) = network
    stream = analysis(simulation_id, [])
    send(session, stream, anomaly(code, 60, 90, "congestion"))
    read = client.get(f"/api/v1/analyses/{stream['id']}").json()
    assert (read["mode"], read["status"], read["anomalies"]) == ("stream", "running", 1)
    send(session, stream, completed=True)
    assert client.get(f"/api/v1/analyses/{stream['id']}").json()["status"] == "completed"


def test_different_content_is_a_conflict_and_changes_nothing(client, session, network):  # noqa: F811
    simulation_id, (code, other) = network
    stream, item = analysis(simulation_id, []), anomaly(code, 60, 90, "congestion", "congestion")
    send(session, stream, item)
    before = snapshot(client, stream["id"])
    changed = copy.deepcopy(item)
    changed["assessments"][1]["classification"] = "interference"
    for document, step in (
        (stream, changed),
        (stream, {**item, "cell_code": other}),
        ({**stream, "ended_at": "2026-01-07T00:00:00Z"}, item),
    ):
        with pytest.raises(ConflictError):
            send(session, document, step)
    assert snapshot(client, stream["id"]) == before


def test_stream_does_not_touch_a_batch_analysis(client, session, network):  # noqa: F811
    simulation_id, (code, _) = network
    whole = analysis(simulation_id, [anomaly(code, 60, 90, "congestion")])
    assert client.post("/api/v1/analyses", json=whole).status_code == 201
    with pytest.raises(ConflictError):
        send(session, whole, whole["anomalies"][0])
    stream = analysis(simulation_id, [])
    send(session, stream, anomaly(code, 60, 90, "congestion"))
    assert client.post("/api/v1/analyses", json=stream).status_code == 409


def test_message_is_validated_like_the_endpoint(session, network):  # noqa: F811
    simulation_id, (code, _) = network
    stream, item = analysis(simulation_id, []), anomaly(code, 60, 90, "congestion")
    item["assessments"][0]["score"] += 5
    with pytest.raises(ValidationError, match="não corresponde"):
        send(session, stream, item)
    with pytest.raises(ValidationError, match="exatamente uma"):
        send(session, stream)
    with pytest.raises(NotFoundError):
        send(session, stream, anomaly("CELL-X", 60, 90, "congestion"))
    assert session.scalar(select(func.count()).select_from(AnalysisRun)) == 0


def change_status(client, session, status) -> str:
    incident = session.scalar(select(Incident.id))
    response = client.patch(f"/api/v1/incidents/{incident}/status", json={"status": status})
    assert response.status_code == 200, response.text
    return str(incident)


def test_acknowledged_incident_keeps_receiving_but_is_not_dismissed(client, session, network):  # noqa: F811
    simulation_id, (code, _) = network
    stream = analysis(simulation_id, [])
    first = anomaly(code, 60, 90, "congestion", "normal_variation")
    second = anomaly(code, 120, 150, "congestion", "congestion")
    sequence = steps([first, second])
    send(session, stream, sequence[0])
    incident = change_status(client, session, "ACKNOWLEDGED")
    for step in sequence[1:]:
        send(session, stream, step)
    detail = client.get(f"/api/v1/incidents/{incident}").json()
    assert detail["status"] == "ACKNOWLEDGED" and len(detail["anomalies"]) == 2
    assert [event["sequence"] for event in detail["events"]] == list(range(1, len(detail["events"]) + 1))


@pytest.mark.parametrize("status", ["RESOLVED", "DISMISSED"])
def test_closed_by_the_operator_stays_closed(client, session, network, status):  # noqa: F811
    simulation_id, (code, _) = network
    stream = analysis(simulation_id, [])
    first = anomaly(code, 60, 90, "congestion", "congestion")
    second = anomaly(code, 120, 150, "congestion", "congestion")
    sequence = steps([first, second])
    send(session, stream, sequence[0])
    incident = change_status(client, session, status)
    for step in sequence[1:]:
        send(session, stream, step)
    detail = client.get(f"/api/v1/incidents/{incident}").json()
    assert detail["status"] == status and len(detail["anomalies"]) == 1
    assert detail["events"][-1]["event_type"] == "anomaly_ended"
    assert session.scalar(select(func.count()).select_from(Incident)) == 2


def test_anomaly_still_open_at_the_end_gets_its_last_extent(session, network):  # noqa: F811
    simulation_id, (code, _) = network
    stream, item = analysis(simulation_id, []), anomaly(code, 60, 120, "congestion")
    partial, whole = steps([item])
    send(session, stream, partial)
    assert send(session, stream, whole)
    assert not send(session, stream, partial)  # repetida e mais antiga
    session.expire_all()
    assert iso(session.scalar(select(Anomaly)).ended_at) == item["ended_at"]

"""Regras de incidente sobre anomalias montadas a mao, sem banco."""

import uuid
from datetime import UTC, datetime, timedelta

from app.modules.analyses.models import Classification, Severity, Stage
from app.modules.incidents.models import IncidentEventType, IncidentStatus
from app.modules.incidents.rules import AnomalySpec, AssessmentSpec, plan_incidents

T0 = datetime(2026, 1, 5, 12, tzinfo=UTC)
CELL_A, CELL_B = uuid.UUID(int=1), uuid.UUID(int=2)
C, INT, N = Classification.CONGESTION, Classification.INTERFERENCE, Classification.NORMAL_VARIATION


def minutes(value: float) -> datetime:
    return T0 + timedelta(minutes=value)


def anomaly(start, end, confirmation, final=None, cell=CELL_A, number=None):
    """confirmation e final: (classe, score, severidade). Confirmation em start + 5; final em end + 10."""
    assessments = [AssessmentSpec(Stage.CONFIRMATION, minutes(start + 5), *confirmation)]
    if final:
        assessments.append(AssessmentSpec(Stage.FINAL, minutes(end + 10), *final))
    identifier = uuid.UUID(int=number if number is not None else int(start * 1000) + 10)
    return AnomalySpec(identifier, cell, minutes(start), minutes(end), tuple(assessments))


def kinds(incident):
    return [event["event_type"] for event in incident.events]


def test_low_score_or_normal_variation_does_not_open():
    planned = plan_incidents(
        [
            anomaly(0, 30, (C, 24.9, Severity.LOW), (C, 20, Severity.LOW)),
            anomaly(200, 230, (N, 80, Severity.CRITICAL), (N, 80, Severity.CRITICAL)),
        ]
    )
    assert planned == []


def test_opens_at_the_first_justifying_assessment():
    (incident,) = plan_incidents([anomaly(0, 30, (C, 30, Severity.MEDIUM), (C, 35, Severity.MEDIUM))])
    assert incident.opened_at == minutes(5)
    assert incident.status == IncidentStatus.OPEN
    assert kinds(incident) == [
        IncidentEventType.OPENED,
        IncidentEventType.RISK_INCREASED,
        IncidentEventType.ANOMALY_ENDED,
    ]
    assert incident.events[0]["to_status"] == IncidentStatus.OPEN
    assert [event["sequence"] for event in incident.events] == [1, 2, 3]


def test_opens_only_at_final_when_confirmation_does_not_justify():
    (incident,) = plan_incidents([anomaly(0, 30, (N, 60, Severity.HIGH), (INT, 40, Severity.MEDIUM))])
    assert incident.opened_at == minutes(40)
    assert incident.classification == INT
    assert kinds(incident) == [IncidentEventType.OPENED, IncidentEventType.ANOMALY_ENDED]


def test_same_class_within_60_minutes_joins_and_after_that_splits():
    first = anomaly(0, 30, (C, 30, Severity.MEDIUM), (C, 30, Severity.MEDIUM))
    joined = anomaly(90, 100, (C, 55, Severity.HIGH), (C, 55, Severity.HIGH))  # 60 min depois do fim
    late = anomaly(161, 170, (C, 30, Severity.MEDIUM), (C, 30, Severity.MEDIUM))  # 61 min depois
    first_incident, second_incident = plan_incidents([late, joined, first])
    assert first_incident.anomalies == [first.id, joined.id]
    assert IncidentEventType.ANOMALY_ADDED in kinds(first_incident)
    assert (first_incident.severity, first_incident.risk_score) == (Severity.HIGH, 55)
    assert second_incident.anomalies == [late.id]


def test_other_class_opens_another_incident():
    first = anomaly(0, 30, (C, 30, Severity.MEDIUM), (C, 30, Severity.MEDIUM))
    other = anomaly(40, 50, (INT, 30, Severity.MEDIUM), (INT, 30, Severity.MEDIUM))
    assert [incident.classification for incident in plan_incidents([first, other])] == [C, INT]


def test_class_change_is_recorded_and_severity_keeps_the_highest():
    (incident,) = plan_incidents([anomaly(0, 30, (C, 60, Severity.HIGH), (INT, 40, Severity.MEDIUM))])
    assert incident.classification == INT
    assert (incident.severity, incident.risk_score) == (Severity.HIGH, 60)
    reclassified = next(e for e in incident.events if e["event_type"] == IncidentEventType.RECLASSIFIED)
    assert (reclassified["details"]["from"], reclassified["details"]["to"]) == (C, INT)
    assert reclassified["occurred_at"] == minutes(40)


def test_final_normal_variation_dismisses_when_nothing_else_sustains():
    (incident,) = plan_incidents([anomaly(0, 30, (C, 40, Severity.MEDIUM), (N, 10, Severity.LOW))])
    assert incident.status == IncidentStatus.DISMISSED
    assert incident.closed_at == minutes(40)
    last = incident.events[-1]
    assert (last["from_status"], last["to_status"]) == (IncidentStatus.OPEN, IncidentStatus.DISMISSED)
    assert incident.classification == C  # normal_variation nao vira classe de incidente


def test_final_normal_variation_keeps_the_incident_when_another_anomaly_sustains_it():
    first = anomaly(0, 30, (C, 40, Severity.MEDIUM), (C, 40, Severity.MEDIUM))
    second = anomaly(50, 70, (C, 40, Severity.MEDIUM), (N, 10, Severity.LOW))
    (incident,) = plan_incidents([first, second])
    assert incident.status == IncidentStatus.OPEN and incident.closed_at is None


def test_two_cells_at_the_same_time_never_mix():
    a = anomaly(0, 30, (C, 40, Severity.MEDIUM), (C, 40, Severity.MEDIUM), cell=CELL_A, number=1)
    b = anomaly(0, 30, (C, 40, Severity.MEDIUM), (C, 40, Severity.MEDIUM), cell=CELL_B, number=2)
    planned = plan_incidents([b, a])
    assert sorted((incident.cell_id, tuple(incident.anomalies)) for incident in planned) == [
        (CELL_A, (a.id,)),
        (CELL_B, (b.id,)),
    ]


def test_dismissed_incident_is_not_reused():
    first = anomaly(0, 30, (C, 40, Severity.MEDIUM), (N, 10, Severity.LOW))
    second = anomaly(50, 70, (C, 40, Severity.MEDIUM))
    dismissed, reopened = plan_incidents([first, second])
    assert dismissed.status == IncidentStatus.DISMISSED
    assert reopened.status == IncidentStatus.OPEN and reopened.anomalies == [second.id]


def test_system_never_resolves():
    planned = plan_incidents(
        [
            anomaly(
                0,
                30,
                (Classification.OUTAGE, 90, Severity.CRITICAL),
                (Classification.OUTAGE, 90, Severity.CRITICAL),
            )
        ]
    )
    assert planned[0].status == IncidentStatus.OPEN
    assert IncidentEventType.ANOMALY_ENDED in kinds(planned[0])

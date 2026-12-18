from datetime import timedelta

import numpy as np
import pytest
from conftest import INDICATORS, build, series, table

from network_simulator.errors import SimulatorError
from network_simulator.events import plan_events

TYPES = ("congestion", "interference", "outage", "backhaul_degradation")


def explicit(start: str, end: str, event_type: str = "congestion", severity: float = 0.5, cell="CELL-001"):
    return {
        "cell_code": cell,
        "event_type": event_type,
        "severity": severity,
        "started_at": start,
        "ended_at": end,
    }


def at_noon(event_type: str, severity: float = 0.5) -> dict:
    return explicit("2026-01-05T12:00:00-03:00", "2026-01-05T15:00:00-03:00", event_type, severity)


NOON = slice(144, 180)


def random(event_type="congestion", count=2, severity=(0.3, 0.7), duration=(30, 120)) -> dict:
    return {
        "event_type": event_type,
        "count_per_cell": count,
        "severity": dict(zip(("min", "max"), severity, strict=True)),
        "duration_minutes": dict(zip(("min", "max"), duration, strict=True)),
    }


def relative_change(raw, event_type: str, severity: float = 0.5) -> dict[str, float]:
    """Variacao media na janela do evento, em relacao a mesma seed sem evento."""
    normal = series(build(raw))["CELL-001"]
    changed = series(build(raw, events={"explicit": [at_noon(event_type, severity)]}))["CELL-001"]
    return {
        name: float(np.nanmean(changed[name][NOON]) - np.nanmean(normal[name][NOON]))
        / abs(float(np.nanmean(normal[name][NOON])))
        for name in INDICATORS
    }


# Direcao esperada e, em seguida, o que nao deve mudar.
EFFECTS = {
    "congestion": (
        {
            "prb_utilization": 1,
            "active_connections": 1,
            "throughput_dl": -1,
            "throughput_ul": -1,
            "latency_ms": 1,
            "packet_loss": 1,
        },
        ["rsrp"],
    ),
    "interference": (
        {
            "sinr": -1,
            "throughput_dl": -1,
            "throughput_ul": -1,
            "packet_loss": 1,
            "handover_success_rate": -1,
        },
        ["rsrp", "active_connections"],
    ),
    "backhaul_degradation": (
        {"latency_ms": 1, "packet_loss": 1, "throughput_dl": -1, "throughput_ul": -1},
        ["rsrp", "sinr"],
    ),
}


@pytest.mark.parametrize("event_type", EFFECTS)
def test_effect_has_the_expected_direction_and_grows_with_severity(raw, event_type):
    expected, unchanged = EFFECTS[event_type]
    changes = [relative_change(raw, event_type, severity) for severity in (0.2, 0.5, 0.9)]
    for name, direction in expected.items():
        mild, medium, severe = (change[name] * direction for change in changes)
        assert 0 < mild < medium < severe, name
    for name in unchanged:
        assert [change[name] for change in changes] == pytest.approx([0, 0, 0], abs=0.01), name


def test_congestion_reaches_overload_even_at_dawn(raw):
    dawn, plateau = slice(24, 48), slice(30, 42)  # 2h as 4h
    assert series(build(raw))["CELL-001"]["prb_utilization"][dawn].max() < 35
    for severity, minimum in ((0.1, 79), (0.3, 80), (1, 90)):
        event = explicit("2026-01-05T02:00:00-03:00", "2026-01-05T04:00:00-03:00", severity=severity)
        prb = series(build(raw, events={"explicit": [event]}))["CELL-001"]["prb_utilization"]
        assert prb[plateau].min() > minimum


@pytest.mark.parametrize("event_type", EFFECTS)
def test_effect_is_gradual(raw, event_type):
    name, direction = {
        "congestion": ("prb_utilization", 1),
        "interference": ("sinr", -1),
        "backhaul_degradation": ("latency_ms", 1),
    }[event_type]
    normal = series(build(raw))["CELL-001"][name]
    changed = series(build(raw, events={"explicit": [at_noon(event_type, 0.8)]}))["CELL-001"][name]
    effect = (changed - normal)[NOON] * direction
    assert (effect > 0).all()
    assert effect[0] < effect[4] < effect[9]
    assert effect[-1] < effect[-5] < effect[-10]


def test_outage_has_zero_availability_and_no_indicators(raw):
    cell = series(build(raw, events={"explicit": [at_noon("outage", 0.2)]}))["CELL-001"]
    assert (cell["availability"][NOON] == 0).all()
    for name in INDICATORS:
        if name != "availability":
            assert np.isnan(cell[name][NOON]).all()
    assert (np.delete(cell["availability"], np.r_[NOON]) > 0).all()


@pytest.mark.parametrize("event_type", TYPES)
def test_event_changes_nothing_outside_its_window(raw, event_type):
    before = series(build(raw))
    after = series(build(raw, events={"explicit": [at_noon(event_type, 1)]}))
    for name in INDICATORS:
        np.testing.assert_array_equal(before["CELL-002"][name], after["CELL-002"][name])
        for part in (slice(0, NOON.start), slice(NOON.stop, None)):
            np.testing.assert_array_equal(before["CELL-001"][name][part], after["CELL-001"][name][part])


def test_adding_an_event_to_random_ones_changes_nothing_else(raw):
    events = {"random": [random(), random("outage", 1)]}
    before, after = (
        build(raw, events=events),
        build(raw, events={**events, "random": [*events["random"], random("interference", 1)]}),
    )
    for code, planned in before.events.items():
        new = [event for event in after.events[code] if event not in planned]
        assert len(new) == 1
        assert len(after.events[code]) == len(planned) + 1
        outside = np.ones(before.config.steps, dtype=bool)
        outside[new[0].start : new[0].end] = False
        for name in INDICATORS:
            np.testing.assert_array_equal(
                series(before)[code][name][outside], series(after)[code][name][outside]
            )


def test_adding_an_explicit_event_does_not_move_random_ones(raw):
    events = {"random": [random(count=3)]}
    before = build(raw, events=events)
    last = max(event.end for event in before.events["CELL-001"])
    first = min(event.start for event in before.events["CELL-001"])
    step = last if last < before.config.steps else first - 1
    start = before.config.start + step * before.config.interval
    extra = explicit(start.isoformat(), (start + before.config.interval).isoformat())
    after = build(raw, events={**events, "explicit": [extra]})
    assert set(before.events["CELL-001"]) < set(after.events["CELL-001"])
    assert before.events["CELL-002"] == after.events["CELL-002"]


def test_adding_cells_does_not_change_existing_ones(raw):
    events = {"random": [random(event_type) for event_type in TYPES]}
    few = build(raw, events=events)
    many = build(raw, events=events, cells={"count": 5, "prefix": "CELL"})
    assert few.cells == many.cells[:2]
    for code, cell in series(few).items():
        assert few.events[code] == many.events[code]
        for name in INDICATORS:
            np.testing.assert_array_equal(cell[name], series(many)[code][name])


def test_random_events_respect_the_configuration(raw):
    specs = [random(event_type, count=3) for event_type in TYPES]
    dataset = build(raw, duration_days=7, events={"random": specs})
    for events in dataset.events.values():
        assert sorted(event.event_type for event in events) == sorted(TYPES * 3)
        for event in events:
            assert 0.3 <= event.severity <= 0.7
            assert 30 <= event.steps * 5 <= 120
            assert 0 <= event.start < event.end <= dataset.config.steps
        assert all(a.end <= b.start for a, b in zip(events, events[1:], strict=False))
    assert len({(e.start, e.severity) for events in dataset.events.values() for e in events}) == 24


def test_events_at_the_edges_of_the_period(raw):
    dataset = build(
        raw,
        events={
            "explicit": [
                explicit("2026-01-05T00:00:00-03:00", "2026-01-05T01:00:00-03:00", "outage"),
                explicit("2026-01-06T23:00:00-03:00", "2026-01-07T00:00:00-03:00", "outage"),
            ]
        },
    )
    down = series(dataset)["CELL-001"]["availability"] == 0
    assert down[:12].all()
    assert down[-12:].all()
    assert down.sum() == 24
    key = dataset.answer_key()
    assert key[0]["started_at"] == "2026-01-05T03:00:00Z"
    assert key[1]["ended_at"] == "2026-01-07T03:00:00Z"


@pytest.mark.parametrize(("event_type", "name"), [("outage", "availability"), ("interference", "sinr")])
def test_event_with_a_single_measurement(raw, event_type, name):
    event = explicit("2026-01-05T12:00:00-03:00", "2026-01-05T12:05:00-03:00", event_type)
    normal, changed = series(build(raw)), series(build(raw, events={"explicit": [event]}))
    different = np.flatnonzero(normal["CELL-001"][name] != changed["CELL-001"][name])
    assert different.tolist() == [144]


def test_adjacent_events_are_allowed(raw):
    events = [
        explicit("2026-01-05T12:00:00Z", "2026-01-05T13:00:00Z"),
        explicit("2026-01-05T13:00:00Z", "2026-01-05T14:00:00Z", "outage"),
    ]
    assert len(build(raw, events={"explicit": events}).events["CELL-001"]) == 2


@pytest.mark.parametrize(
    ("events", "message"),
    [
        ({"explicit": [explicit("2026-01-05T12:00:00Z", "2026-01-05T12:00:00Z")]}, "ended_at"),
        ({"explicit": [explicit("2026-01-05T12:00:00", "2026-01-05T13:00:00Z")]}, "started_at"),
        ({"explicit": [explicit("2026-01-05T12:00:00Z", 1767618000)]}, "ended_at"),
        ({"explicit": [explicit("2026-01-05T12:01:00Z", "2026-01-05T13:00:00Z")]}, "alinhado"),
        ({"explicit": [explicit("2026-01-05T02:55:00Z", "2026-01-05T13:00:00Z")]}, "fora do período"),
        ({"explicit": [explicit("2026-01-07T02:55:00Z", "2026-01-07T03:05:00Z")]}, "fora do período"),
        ({"explicit": [explicit("2026-01-05T12:00:00Z", "2026-01-05T13:00:00Z", cell="X-1")]}, "X-1"),
        ({"explicit": [explicit("2026-01-05T12:00:00Z", "2026-01-05T13:00:00Z", severity=0)]}, "severity"),
        ({"explicit": [explicit("2026-01-05T12:00:00Z", "2026-01-05T13:00:00Z", "fire")]}, "event_type"),
        (
            {
                "explicit": [
                    explicit("2026-01-05T12:00:00Z", "2026-01-05T13:00:00Z"),
                    explicit("2026-01-05T12:55:00Z", "2026-01-05T14:00:00Z", "outage"),
                ]
            },
            "sobrepostos",
        ),
        ({"random": [random(duration=(0, 10))]}, "duration_minutes"),
        ({"random": [random(duration=(60, 30))]}, "min maior que max"),
        ({"random": [random(severity=(0.5, 0.4))]}, "min maior que max"),
        ({"random": [random(duration=(6, 9))]}, "múltipla"),
        ({"random": [random(duration=(3000, 3000))]}, "Não há espaço"),
        ({"random": [random(count=30, duration=(120, 120))]}, "Não há espaço"),
        ({"random": [random(count=1000) for _ in range(6)]}, "o máximo é 10000"),
        ({"unknown": []}, "unknown"),
    ],
)
def test_invalid_events(raw, events, message):
    with pytest.raises(SimulatorError, match=message):
        build(raw, events=events)


def test_explicit_event_over_a_random_one_is_rejected(raw):
    events = {"random": [random(count=1)]}
    drawn = build(raw, events=events).events["CELL-001"][0]
    start = build(raw).config.start + timedelta(minutes=5 * drawn.start)
    overlapping = explicit(start.isoformat(), (start + timedelta(minutes=5)).isoformat())
    with pytest.raises(SimulatorError, match="sobrepostos"):
        build(raw, events={**events, "explicit": [overlapping]})


def test_order_of_explicit_events_is_irrelevant(raw):
    events = [
        explicit("2026-01-05T12:00:00Z", "2026-01-05T13:00:00Z"),
        explicit("2026-01-05T20:00:00Z", "2026-01-05T21:00:00Z", "outage"),
    ]
    one = build(raw, events={"explicit": events})
    other = build(raw, events={"explicit": events[::-1]})
    assert one.run_id == other.run_id
    assert plan_events(one.config) == plan_events(other.config)


def test_metrics_have_no_hint_of_the_answer_key(raw):
    with_events = table(build(raw, events={"random": [random(event_type) for event_type in TYPES]}))
    without = table(build(raw))
    assert with_events.schema == without.schema
    assert with_events.num_rows == without.num_rows
    assert len(with_events["source"].unique()) == len(with_events["schema_version"].unique()) == 1

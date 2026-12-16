import json

import numpy as np
import pyarrow as pa
import pytest
from conftest import DISTURBANCES, INDICATORS, build, series, table
from test_events import NOON, TYPES, at_noon, explicit, random

from network_simulator.dataset import write_dataset
from network_simulator.disturbances import DisturbanceType
from network_simulator.errors import SimulatorError

DAILY = 288


def only(kind: str, **changes) -> dict:
    return {kind: {**DISTURBANCES[kind], **changes}}


def rows(dataset) -> dict[tuple, tuple]:
    """Linhas pela chave (celula, instante), sem os IDs, que dependem da configuracao."""
    return {
        (row["cell_code"], row["timestamp"]): tuple(row[name] for name in INDICATORS)
        for row in table(dataset).to_pylist()
    }


def test_disabled_when_omitted(raw):
    dataset = build(raw)
    assert dataset.disturbance_log() == []
    assert dataset.total_rows == 2 * 2 * DAILY
    assert table(dataset).num_rows == dataset.total_rows


def test_same_seed_gives_the_same_disturbances_with_or_without_events(raw):
    events = {"random": [random(event_type) for event_type in TYPES]}
    quiet = build(raw, disturbances=DISTURBANCES)
    assert quiet.disturbance_log()
    assert quiet.disturbance_log() == build(raw, disturbances=DISTURBANCES).disturbance_log()
    assert quiet.disturbance_log() == build(raw, disturbances=DISTURBANCES, events=events).disturbance_log()
    assert quiet.disturbance_log() != build(raw, disturbances=DISTURBANCES, seed=8).disturbance_log()


@pytest.mark.parametrize("event_type", TYPES)
def test_event_changes_no_value_or_row_outside_its_window(raw, event_type):
    # Muitas medicoes ausentes, para que varias caiam perto e dentro da janela.
    settings = {**DISTURBANCES, "missing": {"fraction": 0.3}}
    before = build(raw, disturbances=settings)
    after = build(raw, disturbances=settings, events={"explicit": [at_noon(event_type, 1)]})
    start, end = (before.config.start + step * before.config.interval for step in (NOON.start, NOON.stop))

    def outside(dataset) -> dict:
        return {k: v for k, v in rows(dataset).items() if k[0] != "CELL-001" or not start <= k[1] < end}

    assert outside(before) == outside(after)
    assert rows(before) != rows(after)


def test_adding_cells_does_not_change_existing_ones(raw):
    few = build(raw, disturbances=DISTURBANCES)
    many = build(raw, disturbances=DISTURBANCES, cells={"count": 4, "prefix": "CELL"})
    assert rows(few).items() <= rows(many).items()


def test_disabling_one_kind_does_not_change_the_others(raw):
    everything = build(raw, disturbances=DISTURBANCES).disturbance_log()
    fewer = build(raw, disturbances={k: v for k, v in DISTURBANCES.items() if k != "loss_spike"})
    assert fewer.disturbance_log() == [i for i in everything if i["disturbance_type"] != "loss_spike"]


def test_frequency_magnitude_and_duration(raw):
    dataset = build(raw, disturbances=DISTURBANCES, duration_days=60, cells={"count": 10, "prefix": "CELL"})
    cell_days = 600
    for kind in DisturbanceType:
        spec = DISTURBANCES[kind]
        items = [item for cell in dataset.disturbances.values() for item in cell.items if item.kind is kind]
        assert len(items) / cell_days == pytest.approx(spec["per_day"], rel=0.25)
        assert all(spec["magnitude"]["min"] <= item.magnitude <= spec["magnitude"]["max"] for item in items)
        minutes = [5 * (item.end - item.start) for item in items if item.end < dataset.config.steps]
        assert (min(minutes), max(minutes)) == tuple(spec["duration_minutes"].values())
    missing = 1 - dataset.total_rows / (cell_days * DAILY)
    assert missing == pytest.approx(0.005, rel=0.15)


@pytest.mark.parametrize(
    ("kind", "name", "direction"),
    [("loss_spike", "packet_loss", 1), ("latency_spike", "latency_ms", 1), ("sinr_dip", "sinr", -1)],
)
def test_spikes_change_the_indicator_by_the_magnitude(raw, kind, name, direction):
    normal = series(build(raw))["CELL-001"]
    dataset = build(raw, disturbances=only(kind, per_day=10))
    changed = series(dataset)["CELL-001"]
    effect = dataset.disturbances["CELL-001"].effect(DisturbanceType(kind))
    assert (effect > 0).any()
    np.testing.assert_allclose((changed[name] - normal[name]) * direction, effect, atol=0.03)
    for other in ("rsrp", "prb_utilization", "active_connections"):
        np.testing.assert_array_equal(changed[other], normal[other])


def test_traffic_surge_alone_does_not_exceed_its_limit(raw):
    # Demanda de 0,72 corresponde a 70,45% de PRB pela saturacao do modelo.
    limit = 100 * 0.72 / (1 + 0.72**6) ** (1 / 6)
    settings = only("traffic_surge", per_day=20, magnitude={"min": 0.4, "max": 0.4})
    changes = {"duration_days": 14, "cells": {"count": 8, "prefix": "CELL"}}
    normal, surged = series(build(raw, **changes)), series(build(raw, **changes, disturbances=settings))
    reached = 0.0
    for code, cell in normal.items():
        before, after = cell["prb_utilization"], surged[code]["prb_utilization"]
        assert (after >= before).all()
        assert after[after > before].max() <= limit + 0.01
        # Quem ja estava acima do limite sem o aumento de trafego continua igual.
        np.testing.assert_array_equal(after[before > limit + 0.01], before[before > limit + 0.01])
        reached = max(reached, after[after > before].max())
    assert reached == pytest.approx(limit, abs=0.01)


def test_missing_measurements_have_no_row(raw, tmp_path):
    dataset = build(raw, disturbances={"missing": {"fraction": 0.1}})
    write_dataset(dataset, tmp_path)
    complete, kept = rows(build(raw)), rows(dataset)
    assert 0.05 < 1 - len(kept) / len(complete) < 0.15
    assert kept.items() <= complete.items()

    manifest, log = (
        json.loads((tmp_path / name).read_text("utf-8")) for name in ("manifest.json", "disturbances.json")
    )
    assert manifest["total_rows"] == sum(item["rows"] for item in manifest["files"]) == len(kept)
    assert len(log) == len(complete) - len(kept)
    stored = pa.parquet.read_table(tmp_path / "metrics-0001.parquet")
    instants = {
        (row["cell_code"], row["timestamp"].isoformat().replace("+00:00", "Z")) for row in stored.to_pylist()
    }
    assert not instants & {(item["cell_code"], item["started_at"]) for item in log}


def test_every_event_keeps_at_least_one_measurement(raw):
    events = [
        explicit(f"2026-01-05T{hour:02d}:00:00Z", f"2026-01-05T{hour:02d}:05:00Z") for hour in range(4, 24)
    ]
    settings = {"missing": {"fraction": 0.5}}
    without = build(raw, disturbances=settings).disturbances["CELL-001"].missing
    dataset = build(raw, disturbances=settings, events={"explicit": events})
    missing = dataset.disturbances["CELL-001"].missing
    starts = [event.start for event in dataset.events["CELL-001"]]
    assert without[starts].any()
    assert not missing[starts].any()
    np.testing.assert_array_equal(np.delete(without, starts), np.delete(missing, starts))


def test_duration_shorter_than_the_interval_takes_one_measurement(raw):
    dataset = build(raw, interval_minutes=60, duration_days=30, disturbances=only("loss_spike"))
    items = [item for cell in dataset.disturbances.values() for item in cell.items]
    assert items
    assert {item.end - item.start for item in items} == {1}


def test_metrics_have_no_hint_of_disturbances(raw):
    assert table(build(raw, disturbances=DISTURBANCES)).schema == table(build(raw)).schema


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"unknown": {}}, "unknown"),
        (only("loss_spike", per_day=0), "per_day"),
        (only("loss_spike", per_day=289), "per_day"),
        (only("loss_spike", magnitude={"min": 2, "max": 1}), "min maior que max"),
        (only("loss_spike", magnitude={"min": 0, "max": 1}), "magnitude"),
        (only("sinr_dip", duration_minutes={"min": 0, "max": 5}), "duration_minutes"),
        (only("latency_spike", extra=1), "extra"),
        ({"missing": {"fraction": 1}}, "fraction"),
    ],
)
def test_invalid_settings(raw, settings, message):
    with pytest.raises(SimulatorError, match=message):
        build(raw, disturbances=settings)

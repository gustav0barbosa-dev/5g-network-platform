import json
from pathlib import Path

import numpy as np
import pytest
from conftest import INDICATORS, build, series, table
from jsonschema import Draft202012Validator, FormatChecker

from network_simulator.streams import ar1

SCHEMA = json.loads(
    (Path(__file__).parents[2] / "docs" / "data-dictionary" / "network-metric-event.schema.json").read_text(
        encoding="utf-8"
    )
)


def contract_range(field: str) -> tuple[float, float]:
    schema = SCHEMA["properties"][field]
    schema = schema.get("anyOf", [schema])[0]
    return schema["minimum"], schema["maximum"]


def correlation(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.corrcoef(a, b)[0, 1])


@pytest.fixture(scope="module")
def two_weeks() -> dict:
    from conftest import BASE

    return series(build(BASE, duration_days=14, cells={"count": 8, "prefix": "CELL"}))


def test_rows_follow_the_contract(raw):
    rows = table(build(raw)).to_pylist()
    validator = Draft202012Validator(SCHEMA, format_checker=FormatChecker())
    assert set(rows[0]) == set(SCHEMA["properties"])
    for row in rows:
        assert row["timestamp"].utcoffset().total_seconds() == 0
        validator.validate({**row, "timestamp": row["timestamp"].isoformat()})
        assert row["availability"] > 0
        assert all(row[name] is not None for name in INDICATORS if name != "handover_success_rate")


def test_timestamps_are_complete_and_regular(raw):
    dataset = build(raw)
    for metrics in dataset.metrics():
        instants = [value.as_py() for value in metrics["timestamp"]]
        assert instants[0] == dataset.config.start
        assert instants[-1] == dataset.config.end - dataset.config.interval
        assert {b - a for a, b in zip(instants, instants[1:], strict=False)} == {dataset.config.interval}


def test_handover_is_null_only_sometimes(two_weeks):
    share = np.mean([np.isnan(cell["handover_success_rate"]).mean() for cell in two_weeks.values()])
    assert 0.01 < share < 0.6


def test_load_raises_prb_connections_latency_and_lowers_sinr_and_throughput(two_weeks):
    for cell in two_weeks.values():
        prb = cell["prb_utilization"]
        assert correlation(prb, cell["latency_ms"]) > 0.3
        assert correlation(prb, cell["active_connections"]) > 0.8
        assert correlation(prb, cell["sinr"]) < -0.1
        assert correlation(prb, cell["throughput_dl"]) < -0.3
        assert correlation(cell["sinr"], cell["throughput_dl"]) > 0.2


def test_latency_and_loss_grow_faster_above_80_percent(raw):
    # Uma celula levada alem da capacidade, para cobrir toda a faixa de ocupacao.
    from dataclasses import replace

    from network_simulator.model import Clock, simulate

    dataset = build(raw, duration_days=14)
    cell = simulate(dataset.config, replace(dataset.cells[0], mean_load=0.9), Clock(dataset.config))
    prb = cell["prb_utilization"]
    for name in ("latency_ms", "packet_loss"):
        low, middle, high = (
            np.median(cell[name][(prb >= start) & (prb < start + 10)]) for start in (40, 65, 90)
        )
        assert high - middle > 3 * (middle - low)


@pytest.mark.parametrize("timezone", ["America/Sao_Paulo", "Asia/Tokyo"])
def test_daily_cycle_follows_local_time(raw, timezone):
    dataset = build(raw, timezone=timezone, duration_days=7)
    hour = dataset.clock.week_hour % 24
    for cell in series(dataset).values():
        prb = cell["prb_utilization"]
        peak = prb[(hour >= 18) & (hour < 21)].mean()
        dawn = prb[(hour >= 2) & (hour < 5)].mean()
        assert peak > 2 * dawn


def test_local_clock(raw):
    # Segunda-feira, 0h em Sao Paulo.
    assert build(raw).clock.week_hour[0] == 0
    # Nova York adiantou o relogio em 8/3/2026 (domingo): as 2h viraram 3h.
    clock = build(raw, start="2026-03-08T00:00:00-05:00", timezone="America/New_York").clock
    assert clock.week_hour[23] % 24 == pytest.approx(1 + 55 / 60)
    assert clock.week_hour[24] % 24 == 3


def test_weekend_is_lighter_than_workdays(two_weeks):
    for cell in two_weeks.values():
        days = cell["prb_utilization"].reshape(14, -1).mean(axis=1)
        weekend = np.arange(14) % 7 >= 5
        assert days[weekend].mean() < days[~weekend].mean()


def test_cells_have_different_profiles(two_weeks):
    for name, spread in {"rsrp": 5, "sinr": 2, "throughput_dl": 100, "prb_utilization": 5}.items():
        assert np.ptp([cell[name].mean() for cell in two_weeks.values()]) > spread

    rsrp = [cell["rsrp"] for cell in two_weeks.values()]
    independent = np.corrcoef(rsrp)[np.triu_indices(len(rsrp), k=1)]
    assert np.abs(independent).max() < 0.5


def test_noise_is_autocorrelated():
    noise = ar1(np.random.default_rng(1), 200_000, interval_minutes=5, memory_minutes=60)
    assert noise.mean() == pytest.approx(0, abs=0.05)
    assert noise.std() == pytest.approx(1, abs=0.05)
    phi = np.exp(-5 / 60)
    for lag in (1, 6, 12):
        assert correlation(noise[:-lag], noise[lag:]) == pytest.approx(phi**lag, abs=0.03)


def test_contract_limits_do_not_shape_the_data(two_weeks):
    for name in ("rsrp", "sinr", "throughput_dl", "throughput_ul", "latency_ms"):
        values = np.concatenate([cell[name] for cell in two_weeks.values()])
        assert np.isin(values, contract_range(name)).mean() < 0.001

"""Mudanca gradual de trafego: o drift dos dados, que nao e anomalia."""

from pathlib import Path

import numpy as np
import pytest
from conftest import build, series

from network_simulator.config import load_config, parse_config
from network_simulator.errors import SimulatorError

TREND = {"change": 0.5}


def test_without_trend_the_run_id_does_not_change(raw):
    assert build(raw).run_id == build(raw, traffic_trend=None).run_id
    assert build(raw).run_id != build(raw, traffic_trend=TREND).run_id
    assert "traffic_trend" not in build(raw).parameters["config"]


def test_demand_grows_gradually_and_the_answer_key_does_not_change(raw):
    normal, drifting = build(raw, duration_days=4), build(raw, duration_days=4, traffic_trend=TREND)
    assert normal.answer_key() == drifting.answer_key()
    first, second = series(normal)["CELL-001"], series(drifting)["CELL-001"]
    # No primeiro instante o fator e 1; depois ele cresce, e o trafego sobe junto.
    assert first["active_connections"][0] == second["active_connections"][0]
    day = 288
    gain = [
        np.nanmean(second["prb_utilization"][d * day : (d + 1) * day])
        - np.nanmean(first["prb_utilization"][d * day : (d + 1) * day])
        for d in range(4)
    ]
    assert gain == sorted(gain) and 0 < 3 * gain[0] < gain[-1]
    assert np.nanmean(second["latency_ms"][-day:]) > np.nanmean(first["latency_ms"][-day:])


@pytest.mark.parametrize("change", [-0.95, 3.5])
def test_trend_limits(raw, change):
    with pytest.raises(SimulatorError):
        parse_config({**raw, "traffic_trend": {"change": change}})


def test_drift_configs_are_the_same_network_as_development():
    root = Path(__file__).parents[1] / "configs"
    development, control, drift = (
        load_config(root / f"{name}.yaml") for name in ("development", "drift-control", "drift")
    )
    assert control.seed == drift.seed == development.seed
    assert control.cells == drift.cells == development.cells
    assert control.start >= development.end
    assert control.traffic_trend is None and drift.traffic_trend.change == 0.5
    assert control.model_copy(update={"scenario": "drift", "traffic_trend": drift.traffic_trend}) == drift

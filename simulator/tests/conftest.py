import copy

import numpy as np
import pyarrow as pa
import pytest

from network_simulator.config import parse_config
from network_simulator.dataset import Dataset

INDICATORS = (
    "rsrp",
    "sinr",
    "throughput_dl",
    "throughput_ul",
    "latency_ms",
    "packet_loss",
    "prb_utilization",
    "active_connections",
    "handover_success_rate",
    "availability",
)

BASE = {
    "scenario": "teste",
    "seed": 7,
    "start": "2026-01-05T00:00:00-03:00",
    "duration_days": 2,
    "interval_minutes": 5,
    "timezone": "America/Sao_Paulo",
    "region": {"name": "Teste", "state": "SP"},
    "cells": {"count": 2, "prefix": "CELL"},
}


def _disturbance(per_day: float, magnitude: tuple, duration: tuple) -> dict:
    return {
        "per_day": per_day,
        "magnitude": {"min": magnitude[0], "max": magnitude[1]},
        "duration_minutes": {"min": duration[0], "max": duration[1]},
    }


# Os mesmos valores das configuracoes prontas.
DISTURBANCES = {
    "loss_spike": _disturbance(1.5, (0.15, 0.8), (5, 15)),
    "latency_spike": _disturbance(1.5, (5, 35), (5, 15)),
    "sinr_dip": _disturbance(1.5, (2, 7), (5, 15)),
    "traffic_surge": _disturbance(0.2, (0.15, 0.25), (60, 180)),
    "missing": {"fraction": 0.005},
}


@pytest.fixture
def raw() -> dict:
    """Configuracao minima, para cada teste alterar."""
    return copy.deepcopy(BASE)


def build(raw: dict, **changes) -> Dataset:
    return Dataset(parse_config({**copy.deepcopy(raw), **changes}))


def table(dataset: Dataset) -> pa.Table:
    return pa.concat_tables(dataset.metrics())


def series(dataset: Dataset) -> dict[str, dict[str, np.ndarray]]:
    """Indicadores por celula, com NaN no lugar de nulo."""
    return {
        cell.cell_code: {
            name: metrics[name].to_numpy(zero_copy_only=False).astype(float) for name in INDICATORS
        }
        for cell, metrics in zip(dataset.cells, dataset.metrics(), strict=True)
    }

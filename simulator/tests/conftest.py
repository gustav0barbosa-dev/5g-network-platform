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

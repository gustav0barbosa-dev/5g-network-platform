import json
import uuid
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.modules.metrics.contracts import REQUIRED_WHEN_AVAILABLE, NetworkMetricEvent

SCHEMA = Path(__file__).parents[2] / "docs" / "data-dictionary" / "network-metric-event.schema.json"


@pytest.fixture
def event() -> dict:
    return {
        "event_id": str(uuid.uuid4()),
        "cell_code": "CELL-001",
        "timestamp": "2026-12-16T10:00:00-03:00",
        "source": "simulator",
        "simulation_run_id": str(uuid.uuid4()),
        "rsrp": -85.2,
        "sinr": 18.4,
        "throughput_dl": 620.0,
        "throughput_ul": 75.5,
        "latency_ms": 12.3,
        "packet_loss": 0.1,
        "prb_utilization": 43.0,
        "active_connections": 210,
        "handover_success_rate": 98.7,
        "availability": 100.0,
    }


def test_valid_event_is_normalized_to_utc(event):
    assert NetworkMetricEvent(**event).timestamp.isoformat() == "2026-12-16T13:00:00+00:00"


def test_outage_event_has_no_radio_metrics(event):
    outage = {**event, "availability": 0, "handover_success_rate": None}
    outage |= dict.fromkeys(REQUIRED_WHEN_AVAILABLE)
    assert NetworkMetricEvent(**outage).rsrp is None


def test_missing_kpi_is_rejected_when_cell_is_available(event):
    with pytest.raises(ValidationError, match="latency_ms"):
        NetworkMetricEvent(**{**event, "latency_ms": None})


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("rsrp", -30),
        ("sinr", 41),
        ("packet_loss", 100.1),
        ("latency_ms", -1),
        ("throughput_dl", float("inf")),
        ("active_connections", -1),
        ("active_connections", 2**31),
        ("timestamp", "2026-12-16T10:00:00"),
        ("timestamp", "20261216"),
        ("timestamp", "1700000000.5"),
        ("timestamp", 1_700_000_000),
        ("timestamp", "0001-01-01T00:00:00+03:00"),
        ("simulation_run_id", None),
        ("schema_version", "2.0"),
        ("campo_desconhecido", 1),
    ],
)
def test_invalid_values(event, field, value):
    with pytest.raises(ValidationError):
        NetworkMetricEvent(**{**event, field: value})


def test_exported_schema_is_up_to_date():
    # Se falhar: python scripts/export_contracts.py
    assert json.loads(SCHEMA.read_text(encoding="utf-8")) == NetworkMetricEvent.model_json_schema()

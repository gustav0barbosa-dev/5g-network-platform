import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy.exc import IntegrityError

from app.modules.metrics.contracts import NetworkMetricEvent
from app.modules.metrics.models import NetworkMetric
from app.modules.simulations.models import SimulationRun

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


def contract_range(field: str) -> tuple[float, float]:
    schema = NetworkMetricEvent.model_json_schema()["properties"][field]
    schema = schema.get("anyOf", [schema])[0]
    return schema["minimum"], schema["maximum"]


@pytest.fixture
def cell_id(client, cell_payload) -> uuid.UUID:
    return uuid.UUID(client.post("/api/v1/cells", json=cell_payload).json()["id"])


@pytest.fixture
def add_metric(session, cell_id):
    def add(**values) -> None:
        metric = {
            "event_id": uuid.uuid4(),
            "cell_id": cell_id,
            "timestamp": datetime(2026, 12, 16, tzinfo=UTC),
            "source": "batch",
            "schema_version": "1.0",
            "availability": 0,
        }
        with session.begin_nested():
            session.add(NetworkMetric(**{**metric, **values}))

    return add


@pytest.mark.parametrize("field", INDICATORS)
def test_database_ranges_match_contract(add_metric, field):
    low, high = contract_range(field)
    add_metric(**{field: low})
    add_metric(**{field: high, "timestamp": datetime(2026, 12, 17, tzinfo=UTC)})

    # O teto de active_connections e o proprio limite do INTEGER: o banco nem representa o valor seguinte.
    outside = [low - 1] if field == "active_connections" else [low - 0.001, high + 0.001]
    for value in outside:
        with pytest.raises(IntegrityError, match=f"ck_network_metrics_{field}_range"):
            add_metric(**{field: value, "timestamp": datetime(2026, 12, 18, tzinfo=UTC)})


def test_nullability_matches_contract():
    columns = NetworkMetric.__table__.columns
    nullable = {name for name in INDICATORS if columns[name].nullable}
    assert nullable == {
        name for name in INDICATORS if not NetworkMetricEvent.model_fields[name].is_required()
    }


def test_same_measurement_is_unique_even_without_simulation(add_metric, session):
    add_metric()
    with pytest.raises(IntegrityError, match="uq_network_metrics_cell_id_timestamp_simulation_run_id"):
        add_metric()

    run = SimulationRun(scenario="teste", parameters={}, started_at=datetime(2026, 12, 16, tzinfo=UTC))
    session.add(run)
    session.flush()
    add_metric(simulation_run_id=run.id)  # outra simulacao: outra medicao

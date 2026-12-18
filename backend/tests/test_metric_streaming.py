import json
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from test_ingestions import row

from app.modules.ingestions.streaming import ingest_messages
from app.modules.metrics.models import NetworkMetric


@pytest.fixture(autouse=True)
def cell(client, cell_payload) -> dict:
    return client.post("/api/v1/cells", json=cell_payload).json()


def message(minute: int = 0, **values) -> bytes:
    content = {
        "schema_version": "1.0",
        "event_id": str(uuid.uuid5(uuid.NAMESPACE_OID, str(minute))),
        "source": "batch",
        **row(minute),
        **values,
    }
    return json.dumps(content).encode()


def stored(session) -> int:
    return session.scalar(select(func.count()).select_from(NetworkMetric))


def test_accepts_late_and_out_of_order_and_counts_repeated(session):
    first = ingest_messages(session, [message(10), message(0), message(10), message(5)])
    assert (first.accepted, first.duplicated, first.rejected) == (3, 1, {})
    again = ingest_messages(session, [message(5), message(-600)])
    assert (again.accepted, again.duplicated) == (1, 1)
    assert stored(session) == 4


def test_invalid_messages_do_not_hold_the_valid_ones(session):
    run = str(uuid.uuid4())
    batch = ingest_messages(
        session,
        [
            b"{not json",
            None,
            message(0),
            message(5, rsrp=10),
            message(10, cell_code="CELL-999"),
            message(15, source="simulator", simulation_run_id=run, cell_code="CELL-999"),
            message(20, extra=1),
            message(25, timestamp="2026-12-16T10:00:00"),
        ],
    )
    assert batch.accepted == stored(session) == 1
    reasons = {
        position: [(item["code"], item["field"]) for item in items]
        for position, items in batch.rejected.items()
    }
    assert reasons == {
        0: [("validation_error", None)],
        1: [("validation_error", None)],
        3: [("validation_error", "rsrp")],
        4: [("cell_not_found", "cell_code")],
        5: [("cell_not_found", "cell_code"), ("simulation_run_not_found", "simulation_run_id")],
        6: [("validation_error", "extra")],
        7: [("validation_error", "timestamp")],
    }


def test_event_id_is_required(session):
    content = json.loads(message())
    del content["event_id"]
    batch = ingest_messages(session, [json.dumps(content).encode()])
    assert batch.rejected[0][0]["field"] == "event_id"


def test_same_content_as_the_batch_import(client, session):
    """O mesmo evento por arquivo e por streaming: a segunda entrega e repetida, qualquer que seja a ordem."""
    from test_ingestions import to_csv

    lines = [json.loads(message(minute)) for minute in (0, 5, 10)]
    ingest_messages(session, [json.dumps(line).encode() for line in lines[:2]])
    response = client.post("/api/v1/ingestions", files={"file": ("m.csv", to_csv(lines))})
    assert (response.json()["accepted"], response.json()["duplicated"]) == (1, 2)
    batch = ingest_messages(session, [json.dumps(line).encode() for line in lines])
    assert (batch.accepted, batch.duplicated) == (0, 3)


def test_streamed_metric_has_no_batch(session):
    ingest_messages(session, [message(0)])
    metric = session.scalar(select(NetworkMetric))
    assert metric.ingestion_batch_id is None
    assert metric.timestamp == datetime(2026, 12, 16, 10, tzinfo=UTC)

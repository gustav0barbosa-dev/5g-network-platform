import hashlib
import io
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import func, select, text, update

from app.core.config import settings
from app.modules.ingestions import service
from app.modules.ingestions.models import IngestionBatch, IngestionRejection
from app.modules.metrics.contracts import REQUIRED_WHEN_AVAILABLE
from app.modules.metrics.models import NetworkMetric
from app.modules.simulations.models import SimulationRun

URL = "/api/v1/ingestions"
EXAMPLE = Path(__file__).parents[2] / "docs" / "data-dictionary" / "example-metrics.csv"
START = datetime(2026, 12, 16, 10, tzinfo=UTC)


@pytest.fixture(autouse=True)
def cell(client, cell_payload) -> dict:
    return client.post("/api/v1/cells", json=cell_payload).json()


def row(minute: int = 0, **values) -> dict:
    return {
        "cell_code": "CELL-001",
        "timestamp": (START + timedelta(minutes=minute)).isoformat(),
        "rsrp": -85.2,
        "sinr": 18.4,
        "throughput_dl": 620.0,
        "throughput_ul": 75.5,
        "latency_ms": 12.3,
        "packet_loss": 0.1,
        "prb_utilization": 43.0,
        "active_connections": 210,
        "availability": 100.0,
        **values,
    }


def outage(minute: int = 0) -> dict:
    return {**row(minute), **dict.fromkeys(REQUIRED_WHEN_AVAILABLE), "availability": 0}


def to_csv(rows: list[dict]) -> bytes:
    return pd.DataFrame(rows).to_csv(index=False).encode()


def to_parquet(rows: list[dict]) -> bytes:
    buffer = io.BytesIO()
    pd.DataFrame(rows).to_parquet(buffer, index=False)
    return buffer.getvalue()


@pytest.fixture
def upload(client):
    def send(content: bytes, filename: str = "metricas.csv"):
        return client.post(URL, files={"file": (filename, content)})

    return send


@pytest.fixture
def ingest(upload):
    def send(content: bytes, filename: str = "metricas.csv") -> dict:
        response = upload(content, filename)
        assert response.status_code == 201, response.text
        return response.json()

    return send


def counts(body: dict) -> tuple[int, int, int, int]:
    result = tuple(body[key] for key in ("total_rows", "accepted", "duplicated", "rejected"))
    assert result[0] == sum(result[1:])
    return result


def rejections(client, body: dict) -> list[dict]:
    return client.get(f"{URL}/{body['id']}/rejections").json()


def assert_nothing_saved(session) -> None:
    for model in (IngestionBatch, IngestionRejection, NetworkMetric):
        assert session.scalar(select(func.count()).select_from(model)) == 0


def test_documented_example(client, ingest):
    body = ingest(EXAMPLE.read_bytes())
    assert counts(body) == (7, 4, 0, 3)
    assert [item["row_number"] for item in rejections(client, body)] == [5, 6, 7]


def test_response_and_batch_record(client, ingest):
    content = to_csv([row(0), row(1)])
    body = ingest(content)
    assert set(body) == {"id", "filename", "total_rows", "accepted", "duplicated", "rejected"}
    assert body["filename"] == "metricas.csv"
    assert counts(body) == (2, 2, 0, 0)

    saved = client.get(f"{URL}/{body['id']}").json()
    assert body.items() <= saved.items()
    assert saved["file_sha256"] == hashlib.sha256(content).hexdigest()


@pytest.mark.parametrize("with_event_id", [True, False])
def test_importing_the_same_file_twice_does_not_duplicate(ingest, session, with_event_id):
    rows = [row(minute) for minute in range(3)]
    if with_event_id:
        rows = [{**item, "event_id": str(uuid.uuid4())} for item in rows]
    content = to_csv([*rows, {**rows[0], "rsrp": 0}])

    assert counts(ingest(content)) == (4, 3, 0, 1)
    ids = set(session.scalars(select(NetworkMetric.event_id)))
    assert counts(ingest(content)) == (4, 0, 3, 1)
    assert set(session.scalars(select(NetworkMetric.event_id))) == ids


def test_generated_id_does_not_depend_on_the_timezone_used(ingest):
    assert counts(ingest(to_csv([row(timestamp="2026-12-16T10:00:00Z")])))[1] == 1
    assert counts(ingest(to_csv([row(timestamp="2026-12-16T07:00:00-03:00")]))) == (1, 0, 1, 0)


def test_generated_id_is_stable():
    # Fixado de proposito: se mudar, arquivos ja importados deixam de ser reconhecidos.
    event = service._to_event(row())
    assert event.event_id == uuid.UUID("5675f46a-5df2-5d41-b3ab-040d789df730")


def test_duplicates_inside_the_file(ingest, session):
    assert counts(ingest(to_csv([row(0), row(0), row(1), row(0, rsrp=-90)]))) == (4, 2, 2, 0)
    # A primeira ocorrencia prevalece.
    first = session.scalar(select(NetworkMetric).where(NetworkMetric.timestamp == START))
    assert first.rsrp == -85.2


def test_mixed_file_reports_each_invalid_row(client, ingest, session):
    run_id = str(uuid.uuid4())
    body = ingest(
        to_csv(
            [
                row(0),
                row(1, rsrp=-20, sinr=99),
                row(2, cell_code="CELL-999"),
                row(3),
                row(4, simulation_run_id=run_id),
                row(5, latency_ms=None),
                row(6, packet_loss="abc"),
                row(7, cell_code="CELL-999", simulation_run_id=run_id),
            ]
        )
    )
    assert counts(body) == (8, 2, 0, 6)

    found = rejections(client, body)
    assert [(item["row_number"], item["code"], item["field"]) for item in found] == [
        (2, "validation_error", "rsrp"),
        (2, "validation_error", "sinr"),
        (3, "cell_not_found", "cell_code"),
        (5, "simulation_run_not_found", "simulation_run_id"),
        (6, "validation_error", None),
        (7, "validation_error", "packet_loss"),
        (8, "cell_not_found", "cell_code"),
        (8, "simulation_run_not_found", "simulation_run_id"),
    ]
    assert all(item["message"] for item in found)
    assert "latency_ms" in found[4]["message"]
    assert found[5]["raw_data"]["packet_loss"] == "abc"
    assert found[5]["raw_data"]["simulation_run_id"] is None
    assert set(session.scalars(select(NetworkMetric.timestamp))) == {START, START + timedelta(minutes=3)}


def test_rejections_are_paginated(client, ingest):
    body = ingest(to_csv([row(minute, rsrp=0) for minute in range(5)]))
    page = client.get(f"{URL}/{body['id']}/rejections", params={"limit": 2, "offset": 2}).json()
    assert [item["row_number"] for item in page] == [3, 4]


def test_csv_and_parquet_give_the_same_result(client, ingest, session):
    rows = [row(0), outage(1), row(2, rsrp=-20), row(3, cell_code="CELL-999"), row(0)]
    columns = [c.name for c in NetworkMetric.__table__.columns]
    for name in ("id", "ingestion_batch_id", "created_at", "updated_at"):
        columns.remove(name)

    def run(content: bytes, filename: str):
        body = ingest(content, filename)
        query = select(*(getattr(NetworkMetric, name) for name in columns)).order_by(NetworkMetric.timestamp)
        metrics = [tuple(item) for item in session.execute(query)]
        errors = [{**item, "raw_data": None} for item in rejections(client, body)]
        session.execute(NetworkMetric.__table__.delete())
        return counts(body), metrics, errors

    from_csv = run(to_csv(rows), "metricas.csv")
    assert from_csv[0] == (5, 2, 1, 2)
    assert run(to_parquet(rows), "metricas.parquet") == from_csv

    native = [{**item, "timestamp": pd.Timestamp(item["timestamp"])} for item in rows]
    assert run(to_parquet(native), "METRICAS.PARQUET") == from_csv


def test_parquet_special_values_become_valid_json(client, ingest):
    rows = [
        row(0, timestamp=pd.Timestamp(START), rsrp=float("nan")),
        row(1, timestamp=pd.NaT),
        row(2, timestamp=pd.Timestamp(START), latency_ms=float("inf")),
    ]
    found = rejections(client, ingest(to_parquet(rows), "metricas.parquet"))
    assert [(item["row_number"], item["field"]) for item in found] == [
        (1, None),
        (2, "timestamp"),
        (3, "latency_ms"),
    ]
    assert found[0]["raw_data"]["rsrp"] is None
    assert found[0]["raw_data"]["timestamp"] == START.isoformat()
    assert found[0]["raw_data"]["active_connections"] == 210
    assert found[1]["raw_data"]["timestamp"] is None
    assert found[2]["raw_data"]["latency_ms"] == "inf"


def test_outage_is_accepted_with_empty_indicators(ingest, session):
    assert counts(ingest(to_csv([outage()]))) == (1, 1, 0, 0)
    metric = session.scalar(select(NetworkMetric))
    assert (metric.availability, metric.rsrp, metric.source) == (0, None, "batch")


def test_timestamp_without_timezone_is_rejected(client, ingest):
    body = ingest(to_csv([row(timestamp="2026-12-16T10:00:00")]))
    assert counts(body) == (1, 0, 0, 1)
    assert rejections(client, body)[0]["field"] == "timestamp"


def test_null_character_does_not_break_the_batch(client, ingest):
    body = ingest(to_parquet([row(0), row(1, cell_code="CELL\x00")]), "metricas.parquet")
    assert counts(body) == (2, 1, 0, 1)
    assert rejections(client, body)[0]["raw_data"]["cell_code"] == "CELL�"


def test_accepts_bom_and_empty_optional_columns(ingest):
    optional = {"event_id": None, "source": None, "schema_version": None, "simulation_run_id": None}
    assert counts(ingest(b"\xef\xbb\xbf" + to_csv([row(**optional)]))) == (1, 1, 0, 0)


def test_simulator_rows_are_linked_to_the_run(ingest, session):
    run = SimulationRun(scenario="teste", parameters={}, started_at=START)
    session.add(run)
    session.commit()
    assert counts(ingest(to_csv([row(source="simulator", simulation_run_id=str(run.id)), row()])))[1] == 2
    assert run.id in set(session.scalars(select(NetworkMetric.simulation_run_id)))


VALID = to_csv([row()])


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("metricas.csv", b""),
        ("metricas.csv", b"\n\n"),
        ("metricas.csv", VALID.splitlines()[0]),  # somente o cabecalho
        ("metricas.csv", VALID.replace(b"CELL", "CÉL".encode("latin-1"))),
        ("metricas.csv", VALID + b'CELL-001,"sem fechar'),
        ("metricas.csv", VALID.rstrip() + b",1\n"),  # campo a mais na primeira linha
        ("metricas.csv", VALID + VALID.splitlines()[1] + b",1\n"),  # campo a mais em outra linha
        ("metricas.csv", to_csv([row(extra=1)])),
        ("metricas.csv", to_csv([{k: v for k, v in row().items() if k != "rsrp"}])),
        ("metricas.csv", VALID.replace(b"rsrp", b"sinr", 1)),  # coluna repetida
        ("metricas.parquet", b""),
        ("metricas.parquet", VALID),
        ("metricas.parquet", to_parquet([row()])[:-20]),
        ("metricas.parquet", to_parquet([row()]).replace(b"PAR1", b"XXXX")),
        ("metricas.parquet", to_parquet([row(extra=1)])),
        ("metricas.parquet", to_parquet([{k: v for k, v in row().items() if k != "availability"}])),
        ("metricas.xlsx", VALID),
        ("metricas", VALID),
        ("x" * 252 + ".csv", VALID),
    ],
)
def test_invalid_file_is_422_and_saves_nothing(upload, session, filename, content):
    response = upload(content, filename)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "invalid_file"
    assert_nothing_saved(session)


def test_missing_columns_are_named_in_the_error(upload):
    content = to_csv([{k: v for k, v in row(extra=1).items() if k != "rsrp"}])
    message = upload(content).json()["error"]["message"]
    assert "extra" in message
    assert "rsrp" in message


@pytest.mark.parametrize(("filename", "convert"), [("m.csv", to_csv), ("m.parquet", to_parquet)])
def test_row_limit_is_413_and_saves_nothing(upload, ingest, session, monkeypatch, filename, convert):
    monkeypatch.setattr(settings, "INGESTION_MAX_ROWS", 2)
    response = upload(convert([row(0), row(1), row(2)]), filename)
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"
    assert_nothing_saved(session)
    assert counts(ingest(convert([row(0), row(1)]), filename))[1] == 2


def test_size_limit_is_413_and_saves_nothing(upload, session, monkeypatch):
    monkeypatch.setattr(settings, "INGESTION_MAX_FILE_MB", 1)
    response = upload(VALID + b"\n" * (1024 * 1024))
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"
    assert_nothing_saved(session)


def test_default_limits():
    defaults = type(settings).model_fields
    assert defaults["INGESTION_MAX_FILE_MB"].default == 20
    assert defaults["INGESTION_MAX_ROWS"].default == 100_000


def test_failure_while_writing_undoes_the_whole_batch(upload, session, monkeypatch, caplog):
    # Falha real, provocada pelo banco no segundo bloco; a transacao do teste desfaz o trigger.
    monkeypatch.setattr(service, "INSERT_CHUNK_SIZE", 2)
    session.execute(
        text(
            "CREATE FUNCTION fail_on_999() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
            "IF NEW.active_connections = 999 THEN "
            "IF (SELECT count(*) FROM network_metrics) < 2 THEN RAISE 'primeiro bloco ausente'; END IF; "
            "RAISE 'falha simulada'; END IF; RETURN NEW; END $$"
        )
    )
    session.execute(
        text(
            "CREATE TRIGGER fail_on_999 BEFORE INSERT ON network_metrics "
            "FOR EACH ROW EXECUTE FUNCTION fail_on_999()"
        )
    )
    session.commit()

    response = upload(to_csv([row(0), row(1), row(2, active_connections=999), row(3, rsrp=0)]))

    assert response.status_code == 500
    assert "falha simulada" in caplog.text
    assert_nothing_saved(session)


def test_list_is_paginated_with_most_recent_first(client, ingest, session):
    ids = [ingest(to_csv([row(minute)]))["id"] for minute in range(3)]
    # now() e constante na transacao do teste: as datas precisam ser definidas aqui.
    for day, batch_id in enumerate(ids):
        session.execute(
            update(IngestionBatch)
            .where(IngestionBatch.id == uuid.UUID(batch_id))
            .values(created_at=START + timedelta(days=day))
        )
    session.commit()

    def listed(**params):
        return [item["id"] for item in client.get(URL, params=params).json()]

    assert listed() == ids[::-1]
    assert listed(limit=1, offset=1) == [ids[1]]


@pytest.mark.parametrize("suffix", ["", "/rejections"])
def test_unknown_ingestion_is_404(client, suffix):
    response = client.get(f"{URL}/{uuid.uuid4()}{suffix}")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_upload_without_file_is_422(client):
    assert client.post(URL).json()["error"]["code"] == "validation_error"

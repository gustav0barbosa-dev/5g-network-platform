import hashlib
import math
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import batched
from typing import Any, BinaryIO

from pydantic import ValidationError
from sqlalchemy import Uuid, any_, func, insert, literal, select
from sqlalchemy import column as sql_column
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session
from sqlalchemy.sql.dml import ReturningInsert

from app.core.config import settings
from app.core.errors import InvalidFileError, NotFoundError, PayloadTooLargeError
from app.modules.cells.service import find_cell_ids
from app.modules.ingestions.models import IngestionBatch, IngestionRejection
from app.modules.ingestions.reader import Row, read_rows
from app.modules.metrics.contracts import MetricSource, NetworkMetricEvent
from app.modules.metrics.models import NetworkMetric
from app.modules.simulations.models import SimulationRun

INSERT_CHUNK_SIZE = 1000
MAX_FILENAME_LENGTH = 255

# Nunca alterar: mudaria os IDs gerados, e arquivos ja importados deixariam de ser reconhecidos.
EVENT_ID_NAMESPACE = uuid.UUID("6f2b1c9e-0d0a-5c57-9a39-3f1f6d1c7b52")
_NO_EVENT_ID = uuid.UUID(int=0)


@dataclass(frozen=True)
class Rejection:
    row_number: int
    code: str
    field: str | None
    message: str
    raw_data: Row


def ingest_file(session: Session, filename: str, file: BinaryIO) -> IngestionBatch:
    if len(filename) > MAX_FILENAME_LENGTH:
        raise InvalidFileError(f"Nome do arquivo acima de {MAX_FILENAME_LENGTH} caracteres")
    content = _read_limited(file)
    rows = read_rows(filename, content, max_rows=settings.INGESTION_MAX_ROWS)

    events, rejections = _validate(rows)
    metrics, unknown_references = _resolve_references(session, events, rows)
    rejections += unknown_references

    batch = IngestionBatch(
        filename=_storable(filename),
        file_sha256=hashlib.sha256(content).hexdigest(),
        total_rows=len(rows),
        accepted=0,
        duplicated=len(metrics),
        rejected=len(rows) - len(metrics),
    )
    try:
        session.add(batch)
        session.flush()
        batch.accepted = insert_metrics(session, metrics, batch_id=batch.id)
        batch.duplicated = len(metrics) - batch.accepted
        _insert_rejections(session, batch.id, rejections)
        session.commit()
    except Exception:
        session.rollback()
        raise
    return batch


def list_batches(session: Session, *, limit: int = 100, offset: int = 0) -> Sequence[IngestionBatch]:
    query = select(IngestionBatch).order_by(IngestionBatch.created_at.desc(), IngestionBatch.id)
    return session.scalars(query.limit(limit).offset(offset)).all()


def get_batch(session: Session, batch_id: uuid.UUID) -> IngestionBatch:
    batch = session.get(IngestionBatch, batch_id)
    if batch is None:
        raise NotFoundError(f"Ingestão não encontrada: {batch_id}")
    return batch


def list_rejections(
    session: Session, batch_id: uuid.UUID, *, limit: int = 100, offset: int = 0
) -> Sequence[IngestionRejection]:
    get_batch(session, batch_id)
    query = (
        select(IngestionRejection)
        .where(IngestionRejection.batch_id == batch_id)
        .order_by(IngestionRejection.row_number, IngestionRejection.field, IngestionRejection.id)
    )
    return session.scalars(query.limit(limit).offset(offset)).all()


def _read_limited(file: BinaryIO) -> bytes:
    max_bytes = settings.INGESTION_MAX_FILE_MB * 1024 * 1024
    content = file.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise PayloadTooLargeError(f"Arquivo acima do limite de {settings.INGESTION_MAX_FILE_MB} MB")
    return content


def _validate(rows: list[Row]) -> tuple[list[tuple[int, NetworkMetricEvent]], list[Rejection]]:
    events, rejections = [], []
    for row_number, row in enumerate(rows, start=1):
        try:
            events.append((row_number, _to_event(row)))
        except ValidationError as exc:
            rejections += [
                Rejection(
                    row_number,
                    "validation_error",
                    ".".join(str(part) for part in error["loc"]) or None,
                    error["msg"],
                    row,
                )
                for error in exc.errors(include_url=False, include_context=False, include_input=False)
            ]
    return events, rejections


def _to_event(row: Row) -> NetworkMetricEvent:
    # Sem os nulos, o contrato aplica os proprios valores padrao e acusa os obrigatorios que faltam.
    values = {name: value for name, value in row.items() if value is not None}
    values.setdefault("source", MetricSource.BATCH)
    if "event_id" in values:
        return NetworkMetricEvent.model_validate(values)

    # O ID depende do timestamp ja validado e em UTC; por isso e calculado depois da validacao.
    event = NetworkMetricEvent.model_validate({**values, "event_id": _NO_EVENT_ID})
    return event.model_copy(update={"event_id": _derive_event_id(event)})


def _derive_event_id(event: NetworkMetricEvent) -> uuid.UUID:
    key = (
        event.cell_code,
        event.timestamp.isoformat(),
        event.source.value,
        str(event.simulation_run_id or ""),
    )
    return uuid.uuid5(EVENT_ID_NAMESPACE, "|".join(key))


def _resolve_references(
    session: Session, events: list[tuple[int, NetworkMetricEvent]], rows: list[Row]
) -> tuple[list[dict[str, Any]], list[Rejection]]:
    metrics, unknown = resolve_references(session, events)
    return metrics, [
        Rejection(number, code, field, message, rows[number - 1]) for number, code, field, message in unknown
    ]


def resolve_references(
    session: Session, events: list[tuple[int, NetworkMetricEvent]]
) -> tuple[list[dict[str, Any]], list[tuple[int, str, str, str]]]:
    """Linhas prontas para gravar e, por evento sem celula ou simulacao, (numero, codigo, campo, mensagem)."""
    cell_ids = find_cell_ids(session, {event.cell_code for _, event in events})
    run_ids = _find_simulation_runs(
        session, {event.simulation_run_id for _, event in events if event.simulation_run_id}
    )

    metrics, unknown = [], []
    for number, event in events:
        found = True
        if event.cell_code not in cell_ids:
            found = False
            message = f"Célula não encontrada: {event.cell_code}"
            unknown.append((number, "cell_not_found", "cell_code", message))
        if event.simulation_run_id and event.simulation_run_id not in run_ids:
            found = False
            message = f"Simulação não encontrada: {event.simulation_run_id}"
            unknown.append((number, "simulation_run_not_found", "simulation_run_id", message))
        if found:
            metrics.append({**event.model_dump(exclude={"cell_code"}), "cell_id": cell_ids[event.cell_code]})
    return metrics, unknown


def _find_simulation_runs(session: Session, ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    query = select(SimulationRun.id).where(SimulationRun.id == any_(literal(list(ids), ARRAY(Uuid))))
    return set(session.scalars(query))


def insert_metrics(
    session: Session, metrics: list[dict[str, Any]], *, batch_id: uuid.UUID | None = None
) -> int:
    """Insercao idempotente, igual para lote e streaming. Devolve quantas medicoes eram novas."""
    # Mesma ordem em todas as importacoes: sem isso, duas simultaneas com dados em comum entram em deadlock.
    # A ordenacao e estavel: entre repeticoes da mesma medicao no arquivo, continua valendo a primeira.
    metrics = sorted(metrics, key=_measurement_key)
    accepted = 0
    for chunk in batched(metrics, INSERT_CHUNK_SIZE):
        rows = [{**metric, "id": uuid.uuid4(), "ingestion_batch_id": batch_id} for metric in chunk]
        accepted += len(session.execute(_insert_from_arrays(rows)).all())
    return accepted


def _insert_from_arrays(rows: list[dict[str, Any]]) -> ReturningInsert:
    """Envia um array por coluna, e nao um parametro por valor: cerca de 18 parametros em vez de 18 mil."""
    table = NetworkMetric.__table__
    columns = [table.c[name] for name in rows[0]]
    arrays = [literal([row[column.name] for row in rows], ARRAY(column.type)) for column in columns]
    source = (
        func.unnest(*arrays).table_valued(*[sql_column(c.name, c.type) for c in columns]).render_derived()
    )
    return (
        pg_insert(table)
        .from_select(columns, select(source), include_defaults=False)
        .on_conflict_do_nothing()
        .returning(table.c.event_id)
    )


def _measurement_key(metric: dict[str, Any]) -> tuple:
    return metric["cell_id"], metric["timestamp"], str(metric["simulation_run_id"] or "")


def _insert_rejections(session: Session, batch_id: uuid.UUID, rejections: list[Rejection]) -> None:
    for chunk in batched(rejections, INSERT_CHUNK_SIZE):
        session.execute(
            insert(IngestionRejection.__table__),
            [
                {
                    "batch_id": batch_id,
                    "row_number": item.row_number,
                    "code": item.code,
                    "field": item.field,
                    "message": _storable(item.message),
                    "raw_data": _storable(item.raw_data),
                }
                for item in chunk
            ],
        )


def _storable(value: Any) -> Any:
    """Converte para o que TEXT e JSONB aceitam: sem NaN, infinito ou caractere nulo."""
    if isinstance(value, dict):
        return {_storable(str(key)): _storable(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_storable(item) for item in value]
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value).replace("\x00", "�")

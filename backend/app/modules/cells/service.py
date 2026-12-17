import uuid
from collections.abc import Iterable, Sequence

from sqlalchemy import String, any_, func, literal, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.modules.cells.models import Cell, CellStatus
from app.modules.cells.schemas import CellStats, CellWrite
from app.modules.regions.service import get_region


def list_cells(
    session: Session,
    *,
    region_id: uuid.UUID | None = None,
    status: CellStatus | None = None,
    limit: int = 100,
    offset: int = 0,
) -> Sequence[Cell]:
    query = select(Cell).order_by(Cell.cell_code).limit(limit).offset(offset)
    if region_id is not None:
        query = query.where(Cell.region_id == region_id)
    if status is not None:
        query = query.where(Cell.status == status)
    return session.scalars(query).all()


def get_cell(session: Session, cell_id: uuid.UUID) -> Cell:
    cell = session.get(Cell, cell_id)
    if cell is None:
        raise NotFoundError(f"Célula não encontrada: {cell_id}")
    return cell


def get_cell_by_code(session: Session, cell_code: str) -> Cell:
    cell = session.scalar(select(Cell).where(Cell.cell_code == cell_code))
    if cell is None:
        raise NotFoundError(f"Célula não encontrada: {cell_code}")
    return cell


def find_cell_ids(session: Session, codes: Iterable[str]) -> dict[str, uuid.UUID]:
    """Codigo -> id das celulas que existem, em uma unica consulta."""
    # ANY(array) em vez de IN: um unico parametro, sem esbarrar no limite de 65.535 por consulta.
    query = select(Cell.cell_code, Cell.id).where(Cell.cell_code == any_(literal(list(codes), ARRAY(String))))
    return {code: cell_id for code, cell_id in session.execute(query)}


def get_stats(session: Session) -> CellStats:
    rows = session.execute(select(Cell.status, func.count()).group_by(Cell.status)).all()
    counts = {status.value.lower(): total for status, total in rows}
    by_status = {status.value.lower(): counts.get(status.value.lower(), 0) for status in CellStatus}
    return CellStats(total=sum(by_status.values()), **by_status)


def create_cell(session: Session, data: CellWrite) -> Cell:
    region = get_region(session, data.region_id)
    cell = Cell(**data.model_dump(exclude={"region_id"}), region=region)
    session.add(cell)
    _commit(session, data.cell_code)
    return cell


def replace_cell(session: Session, cell_id: uuid.UUID, data: CellWrite) -> Cell:
    cell = get_cell(session, cell_id)
    cell.region = get_region(session, data.region_id)
    for field, value in data.model_dump(exclude={"region_id"}).items():
        setattr(cell, field, value)
    _commit(session, data.cell_code)
    session.refresh(cell)
    return cell


def update_status(session: Session, cell_id: uuid.UUID, status: CellStatus) -> Cell:
    cell = get_cell(session, cell_id)
    cell.status = status
    session.commit()
    session.refresh(cell)
    return cell


def delete_cell(session: Session, cell_id: uuid.UUID) -> None:
    cell = get_cell(session, cell_id)
    session.delete(cell)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        if getattr(exc.orig, "sqlstate", None) == "23503":  # foreign_key_violation
            raise ConflictError(
                f"Célula {cell.cell_code} tem métricas, eventos de simulação, anomalias ou incidentes "
                "e não pode ser excluída"
            ) from exc
        raise


def _commit(session: Session, cell_code: str) -> None:
    # A unicidade e garantida pelo banco, e nao por um SELECT previo sujeito a concorrencia.
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        if getattr(exc.orig, "sqlstate", None) == "23505":  # unique_violation
            raise ConflictError(f"Célula com cell_code {cell_code} já existe") from exc
        raise

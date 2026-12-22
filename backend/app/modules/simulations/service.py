import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, InvalidInputError, NotFoundError
from app.modules.cells.models import Cell
from app.modules.cells.service import find_cell_ids
from app.modules.simulations.models import SimulationEvent, SimulationRun
from app.modules.simulations.schemas import SimulationCreate, SimulationEventCreate, SimulationEventRead


def register_simulation(session: Session, data: SimulationCreate) -> tuple[SimulationRun, bool]:
    """Grava a simulacao e o gabarito. Devolve False quando o mesmo conteudo ja estava registrado."""
    cell_ids = find_cell_ids(session, {event.cell_code for event in data.events})
    if missing := sorted({event.cell_code for event in data.events} - cell_ids.keys()):
        raise NotFoundError(f"Células não encontradas: {', '.join(missing)}")

    # Ordem fixa: duas requisicoes com eventos em comum nao entram em deadlock.
    events = [
        {**event.model_dump(exclude={"cell_code"}), "cell_id": cell_ids[event.cell_code]}
        for event in sorted(data.events, key=lambda event: event.id)
    ]
    try:
        # Com o mesmo id em outra transacao, o INSERT espera o resultado dela em vez de falhar.
        created = session.scalar(
            pg_insert(SimulationRun.__table__)
            .values(data.model_dump(exclude={"events"}))
            .on_conflict_do_nothing(index_elements=["id"])
            .returning(SimulationRun.__table__.c.id)
        )
        if created and events:
            session.execute(
                insert(SimulationEvent.__table__),
                [{**event, "simulation_run_id": data.id} for event in events],
            )
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        sqlstate = getattr(exc.orig, "sqlstate", None)
        if sqlstate == "23505":  # unique_violation
            raise ConflictError("Há eventos com id já usado em outra simulação") from exc
        if sqlstate == "23503":  # foreign_key_violation
            raise ConflictError("Uma das células foi excluída durante o registro da simulação") from exc
        raise
    except Exception:
        session.rollback()
        raise

    run = get_simulation(session, data.id)
    if not created and not _has_same_content(session, run, data, events):
        raise ConflictError(f"Simulação {data.id} já existe com conteúdo diferente")
    return run, bool(created)


def append_events(session: Session, simulation_id: uuid.UUID, items: list[SimulationEventCreate]) -> int:
    """Eventos injetados com a simulacao em andamento. Repetir nao duplica; devolve quantos eram novos."""
    run = get_simulation(session, simulation_id)
    if any(item.started_at < run.started_at or item.ended_at > run.finished_at for item in items):
        raise InvalidInputError("Há evento fora do período da simulação")
    cell_ids = find_cell_ids(session, {item.cell_code for item in items})
    if missing := sorted({item.cell_code for item in items} - cell_ids.keys()):
        raise NotFoundError(f"Células não encontradas: {', '.join(missing)}")
    rows = [
        {
            **item.model_dump(exclude={"cell_code"}),
            "cell_id": cell_ids[item.cell_code],
            "simulation_run_id": simulation_id,
        }
        for item in sorted(items, key=lambda item: item.id)
    ]
    table = SimulationEvent.__table__
    created = session.scalars(
        pg_insert(table).values(rows).on_conflict_do_nothing(index_elements=["id"]).returning(table.c.id)
    ).all()
    stored = session.execute(
        select(*(table.c[name] for name in rows[0])).where(table.c.id.in_([row["id"] for row in rows]))
    ).mappings()
    if {row["id"]: dict(row) for row in stored} != {row["id"]: row for row in rows}:
        session.rollback()
        raise ConflictError("Há evento já registrado com conteúdo diferente")
    session.commit()
    return len(created)


def list_simulations(session: Session, *, limit: int = 100, offset: int = 0) -> Sequence[SimulationRun]:
    query = select(SimulationRun).order_by(SimulationRun.created_at.desc(), SimulationRun.id)
    return session.scalars(query.limit(limit).offset(offset)).all()


def get_simulation(session: Session, simulation_id: uuid.UUID) -> SimulationRun:
    run = session.get(SimulationRun, simulation_id)
    if run is None:
        raise NotFoundError(f"Simulação não encontrada: {simulation_id}")
    return run


def list_events(
    session: Session, simulation_id: uuid.UUID, *, limit: int = 100, offset: int = 0
) -> list[SimulationEventRead]:
    get_simulation(session, simulation_id)
    event = SimulationEvent
    query = (
        select(
            event.id,
            event.cell_id,
            Cell.cell_code,
            event.event_type,
            event.severity,
            event.started_at,
            event.ended_at,
        )
        .join(Cell, Cell.id == event.cell_id)
        .where(event.simulation_run_id == simulation_id)
        .order_by(event.started_at, event.id)
    )
    rows = session.execute(query.limit(limit).offset(offset)).all()
    return [SimulationEventRead.model_validate(row) for row in rows]


def _has_same_content(
    session: Session, run: SimulationRun, data: SimulationCreate, events: list[dict[str, Any]]
) -> bool:
    header = data.model_dump(exclude={"events"})
    if any(getattr(run, name) != value for name, value in header.items()):
        return False
    columns = ("id", "cell_id", "event_type", "severity", "started_at", "ended_at")
    stored = session.execute(
        select(*(getattr(SimulationEvent, name) for name in columns)).where(
            SimulationEvent.simulation_run_id == run.id
        )
    )
    return {tuple(row) for row in stored} == {tuple(event[name] for name in columns) for event in events}

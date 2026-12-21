import uuid
from collections.abc import Sequence
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, DomainError, InvalidInputError, NotFoundError
from app.infrastructure.messaging import CommandSender
from app.modules.analyses.models import AnalysisMode, AnalysisRun
from app.modules.live.models import ACTIVE_STATUSES, SessionStatus, SimulationSession
from app.modules.live.schemas import InjectionCreate, ProgressUpdate, SessionCreate, SessionRead
from app.modules.simulations.models import SimulationRun

SILENCE = timedelta(seconds=30)
LOST = "O simulador parou de responder"


def start_session(session: Session, data: SessionCreate, username: str, send: CommandSender) -> SessionRead:
    # Uma sessao cujo simulador caiu nao pode impedir a proxima para sempre.
    session.execute(
        update(SimulationSession)
        .where(
            SimulationSession.status.in_(ACTIVE_STATUSES),
            SimulationSession.updated_at < func.now() - SILENCE,
        )
        .values(status=SessionStatus.FAILED, message=LOST)
    )
    live = SimulationSession(**data.model_dump(), status=SessionStatus.REQUESTED, requested_by=username)
    session.add(live)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise ConflictError("Já há uma simulação em andamento. Pare-a antes de iniciar outra") from exc
    # Depois do commit: o simulador responde pela API assim que recebe o comando.
    try:
        send(str(live.id), {"type": "start", "session_id": str(live.id), **data.model_dump()})
    except DomainError as exc:
        live.status, live.message = SessionStatus.FAILED, exc.message
        session.commit()
        raise
    return get_session_detail(session, live.id)


def inject(session: Session, session_id: uuid.UUID, data: InjectionCreate, send: CommandSender) -> None:
    live = _get(session, session_id)
    if live.status != SessionStatus.RUNNING:
        raise ConflictError(f"A simulação não está em andamento ({live.status})")
    if data.cell_code not in live.cell_codes:
        raise InvalidInputError(f"A célula {data.cell_code} não faz parte da rede simulada")
    send(str(live.id), {"type": "inject", "session_id": str(live.id), **data.model_dump(mode="json")})


def stop_session(session: Session, session_id: uuid.UUID, send: CommandSender) -> SessionRead:
    live = _get(session, session_id, lock=True)
    if live.status not in ACTIVE_STATUSES:
        session.rollback()
        raise ConflictError(f"A simulação já terminou ({live.status})")
    live.status = SessionStatus.STOPPING
    session.commit()
    send(str(live.id), {"type": "stop", "session_id": str(live.id)})  # repetir e seguro
    return get_session_detail(session, session_id)


def report_progress(session: Session, session_id: uuid.UUID, data: ProgressUpdate) -> SessionRead:
    live = _get(session, session_id, lock=True)
    if live.status not in ACTIVE_STATUSES:
        status = live.status
        session.rollback()
        if status == data.status:
            return get_session_detail(session, session_id)  # aviso final repetido
        # Encerrada enquanto o simulador estava mudo: ele precisa parar.
        raise ConflictError(f"A simulação já terminou ({status})")
    if data.simulation_run_id and session.get(SimulationRun, data.simulation_run_id) is None:
        session.rollback()
        raise NotFoundError(f"Simulação não encontrada: {data.simulation_run_id}")
    if not (live.status == SessionStatus.STOPPING and data.status == SessionStatus.RUNNING):
        live.status = SessionStatus(data.status)
    for name, value in data.model_dump(exclude={"status"}, exclude_none=True).items():
        setattr(live, name, value)
    live.updated_at = func.now()  # mesmo sem outra mudanca, o aviso conta como sinal de vida
    session.commit()
    return get_session_detail(session, session_id)


def list_sessions(session: Session, *, limit: int = 20) -> list[SessionRead]:
    query = select(SimulationSession).order_by(SimulationSession.created_at.desc(), SimulationSession.id)
    return _read(session, session.scalars(query.limit(limit)).all())


def get_session_detail(session: Session, session_id: uuid.UUID) -> SessionRead:
    return _read(session, [_get(session, session_id)])[0]


def _get(session: Session, session_id: uuid.UUID, *, lock: bool = False) -> SimulationSession:
    query = select(SimulationSession).where(SimulationSession.id == session_id)
    live = session.scalar(
        (query.with_for_update() if lock else query).execution_options(populate_existing=True)
    )
    if live is None:
        session.rollback()
        raise NotFoundError(f"Sessão de simulação não encontrada: {session_id}")
    return live


def _read(session: Session, items: Sequence[SimulationSession]) -> list[SessionRead]:
    now = session.scalar(select(func.now()))
    runs = {item.simulation_run_id for item in items if item.simulation_run_id}
    analyses = dict(
        session.execute(
            select(AnalysisRun.simulation_run_id, AnalysisRun.id)
            .where(AnalysisRun.simulation_run_id.in_(runs), AnalysisRun.mode == AnalysisMode.STREAM)
            .order_by(AnalysisRun.created_at)
        ).all()
    )
    return [
        SessionRead.model_validate(
            {
                **{name: getattr(item, name) for name in SessionRead.model_fields if hasattr(item, name)},
                "responding": item.status not in ACTIVE_STATUSES or now - item.updated_at <= SILENCE,
                "analysis_run_id": analyses.get(item.simulation_run_id),
            }
        )
        for item in items
    ]

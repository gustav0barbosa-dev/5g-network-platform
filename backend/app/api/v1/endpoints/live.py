import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import StreamingResponse

from app.api.security import CurrentUser, oauth2
from app.core.security import read_token
from app.infrastructure.database.session import SessionDep, SessionLocal
from app.infrastructure.messaging import CommandSenderDep
from app.modules.live import service
from app.modules.live.events import event_stream
from app.modules.live.schemas import InjectionCreate, ProgressUpdate, SessionCreate, SessionRead

router = APIRouter(tags=["Ao vivo"])


@router.get(
    "/events",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
    summary="Alertas e incidentes novos, por Server-Sent Events",
)
def stream_events(session: SessionDep, token: Annotated[str, Depends(oauth2)]):
    """Eventos `alert`, a cada avaliação, e `incident`, a cada mudança. O detalhe vem dos outros endpoints."""
    session.close()  # a resposta dura horas, e a conexao usada na autenticacao nao pode ficar presa
    return StreamingResponse(
        event_stream(SessionLocal, read_token(token)[1]),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/simulation-sessions",
    response_model=SessionRead,
    status_code=status.HTTP_201_CREATED,
    responses={409: {"description": "Já há uma simulação em andamento"}},
    summary="Iniciar uma simulação ao vivo, com a rede em funcionamento normal",
)
def start_session(data: SessionCreate, session: SessionDep, user: CurrentUser, send: CommandSenderDep):
    return service.start_session(session, data, user.username, send)


@router.get("/simulation-sessions", response_model=list[SessionRead], summary="Mais recentes primeiro")
def list_sessions(session: SessionDep, limit: Annotated[int, Query(ge=1, le=100)] = 20):
    return service.list_sessions(session, limit=limit)


@router.get("/simulation-sessions/{session_id}", response_model=SessionRead, summary="Andamento da simulação")
def get_session(session_id: uuid.UUID, session: SessionDep):
    return service.get_session_detail(session, session_id)


@router.post(
    "/simulation-sessions/{session_id}/injections",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Injetar uma degradação a partir da próxima medição",
)
def inject(
    session_id: uuid.UUID, data: InjectionCreate, session: SessionDep, send: CommandSenderDep
) -> dict[str, str]:
    """Aceita o comando. O simulador registra o evento no gabarito; se recusar, o motivo fica em `message`."""
    service.inject(session, session_id, data, send)
    return {"status": "accepted"}


@router.post(
    "/simulation-sessions/{session_id}/stop",
    response_model=SessionRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Parar a simulação; a análise é concluída com o que foi enviado",
)
def stop_session(session_id: uuid.UUID, session: SessionDep, send: CommandSenderDep):
    return service.stop_session(session, session_id, send)


@router.put(
    "/simulation-sessions/{session_id}/progress",
    response_model=SessionRead,
    responses={409: {"description": "A sessão já terminou: o simulador deve parar"}},
    summary="Informar o andamento (usado pelo simulador)",
)
def report_progress(session_id: uuid.UUID, data: ProgressUpdate, session: SessionDep):
    return service.report_progress(session, session_id, data)

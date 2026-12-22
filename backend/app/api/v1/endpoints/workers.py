from typing import Annotated

from fastapi import APIRouter, Path

from app.infrastructure.database.session import SessionDep
from app.modules.workers import service
from app.modules.workers.schemas import NAME_PATTERN, HeartbeatCreate, WorkerRead

router = APIRouter(prefix="/workers", tags=["Operação"])


@router.get("", response_model=list[WorkerRead], summary="Processos de fundo e o último sinal de cada um")
def list_workers(session: SessionDep):
    return service.list_workers(session)


@router.put(
    "/{name}/heartbeat",
    response_model=WorkerRead,
    summary="Sinal de vida de um processo de fundo (detector e monitor; os consumidores gravam direto)",
)
def heartbeat(
    name: Annotated[str, Path(max_length=50, pattern=NAME_PATTERN)],
    data: HeartbeatCreate,
    session: SessionDep,
):
    return service.beat(session, name, data.started_at, data.details)

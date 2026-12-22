import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.api.security import CurrentUser
from app.infrastructure.database.session import SessionDep
from app.modules.analyses.models import ModelStatus
from app.modules.model_registry import service
from app.modules.model_registry.schemas import (
    ModelHistoryEntry,
    ModelStatusChange,
    ModelVersionDetail,
    ModelVersionRegister,
    ModelVersionSummary,
)

router = APIRouter(prefix="/model-versions", tags=["Modelos"])


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"description": "Já registrada, com a mesma origem e validação"},
        409: {"description": "O mesmo artefato já existe com outro conteúdo"},
    },
    summary="Registrar uma versão de modelo como candidata",
)
def register_model(
    data: ModelVersionRegister, session: SessionDep, user: CurrentUser, response: Response
) -> dict:
    """Recebe o que `network_analytics register` lê do artefato. Reenviar o mesmo conteúdo não altera nada."""
    model_id, created = service.register_model(session, data, user.username)
    if not created:
        response.status_code = status.HTTP_200_OK
    return {"id": model_id}


@router.get("", response_model=list[ModelVersionSummary], summary="Listar versões, mais recentes primeiro")
def list_models(
    session: SessionDep,
    status: ModelStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
):
    return service.list_models(session, status=status, limit=limit, offset=offset)


@router.get(
    "/active",
    response_model=ModelVersionDetail,
    responses={404: {"description": "Nenhuma versão foi promovida ainda"}},
    summary="A versão ativa, que o detector contínuo usa nas simulações novas",
)
def get_active(session: SessionDep):
    return service.get_active(session)


@router.get(
    "/history",
    response_model=list[ModelHistoryEntry],
    summary="Registros e promoções, mais recentes primeiro",
)
def list_history(
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
):
    return service.list_history(session, limit=limit, offset=offset)


@router.get("/{model_id}", response_model=ModelVersionDetail, summary="Versão com o histórico")
def get_model(model_id: uuid.UUID, session: SessionDep):
    return service.get_model(session, model_id)


@router.post(
    "/{model_id}/promote",
    response_model=ModelVersionDetail,
    responses={409: {"description": "Versão não registrada ou já ativa"}},
    summary="Promover a ativa; a ativa anterior é aposentada",
)
def promote(model_id: uuid.UUID, data: ModelStatusChange, session: SessionDep, user: CurrentUser):
    return service.promote(session, model_id, data.note, user.username)


@router.post(
    "/{model_id}/retire",
    response_model=ModelVersionDetail,
    responses={409: {"description": "A versão é a ativa ou já está aposentada"}},
    summary="Aposentar uma candidata",
)
def retire(model_id: uuid.UUID, data: ModelStatusChange, session: SessionDep, user: CurrentUser):
    return service.retire(session, model_id, data.note, user.username)

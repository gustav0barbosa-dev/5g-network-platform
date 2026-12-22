"""Registro de versoes de modelo e a escolha da versao ativa.

O backend guarda so a identidade e a origem de cada artefato, nunca o arquivo: abrir um artefato executa
codigo, e quem abre e o detector, a partir das pastas dele. O detector consulta a versao ativa e troca
sozinho.
"""

import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.modules.analyses.models import ModelEventType, ModelStatus, ModelVersion, ModelVersionEvent
from app.modules.analyses.service import insert_model_version
from app.modules.model_registry.schemas import (
    ModelHistoryEntry,
    ModelVersionDetail,
    ModelVersionEventRead,
    ModelVersionRegister,
    ModelVersionSummary,
)

# Chave do pg_advisory_xact_lock que enfileira as promocoes. Sem ela, duas promocoes simultaneas podem
# aposentar a mesma versao e uma delas falharia no indice de versao ativa unica.
PROMOTION_LOCK = 0x6D6F64656C  # "model"
# O historico usa a hora real (clock_timestamp), e nao a do inicio da transacao (now): duas promocoes
# seguidas, uma esperando a outra, ficam em ordem.


def register_model(session: Session, data: ModelVersionRegister, username: str) -> tuple[uuid.UUID, bool]:
    """Cria a versao, ou completa a que nasceu de uma analise. False: ja estava registrada, igual."""
    try:
        model_id = insert_model_version(session, data.identity())
        model = _locked(session, model_id)
        registration = data.registration()
        if model.registered_at is not None:
            stored = {name: getattr(model, name) for name in registration}
            if stored != registration:
                raise ConflictError(
                    f"Versão de modelo {data.artifact_sha256} já registrada com outra origem ou validação"
                )
            session.rollback()
            return model_id, False
        now = session.scalar(select(func.clock_timestamp()))
        for name, value in registration.items():
            setattr(model, name, value)
        model.registered_at = now
        _add_event(session, model, ModelEventType.REGISTERED, None, now, username, None, {})
        session.commit()
    except Exception:
        session.rollback()
        raise
    return model_id, True


def promote(session: Session, model_id: uuid.UUID, note: str | None, username: str) -> ModelVersionDetail:
    """Torna a versao ativa e aposenta a anterior, na mesma transacao. Uma versao aposentada pode voltar."""
    try:
        session.execute(select(func.pg_advisory_xact_lock(PROMOTION_LOCK)))
        model = _locked(session, model_id)
        if model.registered_at is None:
            raise ConflictError(
                "A versão não foi registrada: rode `network_analytics register` com o artefato dela antes"
            )
        if model.status == ModelStatus.ACTIVE:
            raise ConflictError("Esta versão já é a ativa")
        now = session.scalar(select(func.clock_timestamp()))
        current = session.scalar(
            select(ModelVersion).where(ModelVersion.status == ModelStatus.ACTIVE).with_for_update()
        )
        if current is not None:
            current.status = ModelStatus.RETIRED
            replaced = {"replaced_by": str(model.id)}
            _add_event(
                session, current, ModelEventType.RETIRED, ModelStatus.ACTIVE, now, username, note, replaced
            )
            session.flush()  # libera o indice de versao ativa unica antes de ativar a nova
        previous, model.status = model.status, ModelStatus.ACTIVE
        details = {"replaced": str(current.id) if current else None}
        _add_event(session, model, ModelEventType.PROMOTED, previous, now, username, note, details)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise ConflictError("Outra promoção mudou a versão ativa ao mesmo tempo. Tente de novo") from exc
    except Exception:
        session.rollback()
        raise
    return get_model(session, model_id)


def retire(session: Session, model_id: uuid.UUID, note: str | None, username: str) -> ModelVersionDetail:
    """Descarta uma candidata. A ativa so sai quando outra e promovida: nunca fica sem modelo ativo."""
    try:
        model = _locked(session, model_id)
        if model.status == ModelStatus.ACTIVE:
            raise ConflictError("A versão ativa só é aposentada pela promoção de outra versão")
        if model.status == ModelStatus.RETIRED:
            raise ConflictError("Esta versão já está aposentada")
        now = session.scalar(select(func.clock_timestamp()))
        previous, model.status = model.status, ModelStatus.RETIRED
        _add_event(session, model, ModelEventType.RETIRED, previous, now, username, note, {})
        session.commit()
    except Exception:
        session.rollback()
        raise
    return get_model(session, model_id)


def list_models(
    session: Session, *, status: ModelStatus | None = None, limit: int = 100, offset: int = 0
) -> list[ModelVersionSummary]:
    query = select(ModelVersion).order_by(ModelVersion.created_at.desc(), ModelVersion.id)
    if status is not None:
        query = query.where(ModelVersion.status == status)
    models = session.scalars(query.limit(limit).offset(offset))
    return [ModelVersionSummary.model_validate(model) for model in models]


def get_model(session: Session, model_id: uuid.UUID) -> ModelVersionDetail:
    model = session.get(ModelVersion, model_id)
    if model is None:
        raise NotFoundError(f"Versão de modelo não encontrada: {model_id}")
    return _detail(session, model)


def get_active(session: Session) -> ModelVersionDetail:
    model = session.scalar(select(ModelVersion).where(ModelVersion.status == ModelStatus.ACTIVE))
    if model is None:
        raise NotFoundError("Nenhuma versão de modelo foi promovida a ativa")
    return _detail(session, model)


def list_history(session: Session, *, limit: int = 100, offset: int = 0) -> list[ModelHistoryEntry]:
    """Todas as mudancas, mais recentes primeiro. Na mesma promocao, a ativacao vem antes da aposentadoria."""
    rows = session.execute(
        select(ModelVersionEvent, ModelVersion.version, ModelVersion.artifact_sha256)
        .join(ModelVersion, ModelVersion.id == ModelVersionEvent.model_version_id)
        .order_by(
            ModelVersionEvent.occurred_at.desc(),
            (ModelVersionEvent.event_type == ModelEventType.PROMOTED).desc(),
            ModelVersionEvent.id,
        )
        .limit(limit)
        .offset(offset)
    )
    return [
        ModelHistoryEntry(
            **ModelVersionEventRead.model_validate(event).model_dump(),
            model_version_id=event.model_version_id,
            version=version,
            artifact_sha256=sha256,
        )
        for event, version, sha256 in rows
    ]


def _locked(session: Session, model_id: uuid.UUID) -> ModelVersion:
    model = session.scalar(select(ModelVersion).where(ModelVersion.id == model_id).with_for_update())
    if model is None:
        raise NotFoundError(f"Versão de modelo não encontrada: {model_id}")
    return model


def _detail(session: Session, model: ModelVersion) -> ModelVersionDetail:
    events = session.scalars(
        select(ModelVersionEvent)
        .where(ModelVersionEvent.model_version_id == model.id)
        .order_by(ModelVersionEvent.sequence)
    )
    return ModelVersionDetail(
        **ModelVersionSummary.model_validate(model).model_dump(),
        events=[ModelVersionEventRead.model_validate(event) for event in events],
    )


def _add_event(
    session: Session,
    model: ModelVersion,
    event_type: ModelEventType,
    from_status: ModelStatus | None,
    occurred_at,
    username: str,
    note: str | None,
    details: dict,
) -> None:
    """Registra a mudanca para o status atual da versao. A linha esta bloqueada: a sequencia nao se repete."""
    sequence = session.scalar(
        select(func.coalesce(func.max(ModelVersionEvent.sequence), 0)).where(
            ModelVersionEvent.model_version_id == model.id
        )
    )
    session.add(
        ModelVersionEvent(
            model_version_id=model.id,
            sequence=sequence + 1,
            event_type=event_type,
            from_status=from_status,
            to_status=model.status,
            occurred_at=occurred_at,
            username=username,
            note=note,
            details=details,
        )
    )

"""Promocoes simultaneas com conexoes e commits reais: uma unica versao ativa e o historico coerente."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from test_model_versions import URL, model

from app.infrastructure.database.session import SessionLocal
from app.main import app
from app.modules.analyses.models import ModelStatus, ModelVersion, ModelVersionEvent


@pytest.fixture
def candidates(migrated_database, as_operator):
    with SessionLocal() as session:
        if session.scalar(select(ModelVersion).where(ModelVersion.status == ModelStatus.ACTIVE)):
            pytest.skip("o banco de testes já tem uma versão ativa gravada")
    with TestClient(app) as client:
        ids = [client.post(URL, json=model(version=f"9.{n}.0")).json()["id"] for n in range(4)]
    yield ids
    with SessionLocal.begin() as session:
        session.execute(delete(ModelVersion).where(ModelVersion.id.in_([uuid.UUID(i) for i in ids])))


def promote_together(ids: list[str]) -> list[int]:
    barrier = Barrier(len(ids))

    def promote(model_id: str) -> int:
        with TestClient(app, raise_server_exceptions=False) as client:
            barrier.wait()
            return client.post(f"{URL}/{model_id}/promote", json={}).status_code

    with ThreadPoolExecutor(len(ids)) as pool:
        return list(pool.map(promote, ids))


def test_simultaneous_promotions_are_serialized(candidates):
    assert promote_together(candidates) == [200] * len(candidates)
    ids = [uuid.UUID(i) for i in candidates]
    with SessionLocal() as session:
        statuses = dict(
            session.execute(
                select(ModelVersion.id, ModelVersion.status).where(ModelVersion.id.in_(ids))
            ).all()
        )
        promoted = session.scalars(
            select(ModelVersionEvent)
            .where(ModelVersionEvent.model_version_id.in_(ids), ModelVersionEvent.event_type == "promoted")
            .order_by(ModelVersionEvent.occurred_at, ModelVersionEvent.created_at)
        ).all()
    assert sorted(statuses.values()) == ["active", "retired", "retired", "retired"]
    # Cada promocao substituiu a anterior: uma corrente unica, que termina na versao ativa.
    chain = {event.details["replaced"]: str(event.model_version_id) for event in promoted}
    current, order = None, []
    while current in chain:
        current = chain[current]
        order.append(current)
    assert len(order) == len(candidates) and statuses[uuid.UUID(order[-1])] == "active"

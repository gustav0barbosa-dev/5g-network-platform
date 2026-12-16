import os
from collections.abc import Iterator

# Os testes usam sempre um banco proprio. Definido antes de importar a aplicacao.
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://network_intelligence:network_intelligence@localhost:5432/network_intelligence_test",
)

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from alembic import command
from app.infrastructure.database.session import engine, get_session
from app.main import app

if not (engine.url.database or "").endswith("_test"):
    raise RuntimeError("TEST_DATABASE_URL precisa apontar para um banco com sufixo _test")


@pytest.fixture(scope="session")
def alembic_config() -> Config:
    return Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))


@pytest.fixture(scope="session")
def migrated_database(alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")


@pytest.fixture
def session(migrated_database: None) -> Iterator[Session]:
    """Cada teste roda em uma transacao desfeita ao final, mesmo que o codigo faca commit."""
    with engine.connect() as connection:
        transaction = connection.begin()
        with Session(
            bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
        ) as db_session:
            yield db_session
        transaction.rollback()


@pytest.fixture
def client(session: Session) -> Iterator[TestClient]:
    app.dependency_overrides[get_session] = lambda: session
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def region(client: TestClient) -> dict:
    response = client.post("/api/v1/regions", json={"name": "Zona Sul", "state": "SP"})
    assert response.status_code == 201
    return response.json()


@pytest.fixture
def cell_payload(region: dict) -> dict:
    return {
        "cell_code": "CELL-001",
        "region_id": region["id"],
        "technology": "5G",
        "band": "n78",
        "status": "ONLINE",
        "latitude": -23.5505,
        "longitude": -46.6333,
        "max_capacity": 1000,
    }

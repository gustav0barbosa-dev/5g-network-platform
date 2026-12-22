import os
from collections.abc import Iterator

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import settings

# Os testes usam sempre um banco proprio, no mesmo servidor configurado para a aplicacao.
# Precisa vir antes de importar session.py, que cria o engine na importacao.
settings.DATABASE_URL = os.environ.get("TEST_DATABASE_URL") or (
    make_url(settings.DATABASE_URL)
    .set(database="network_intelligence_test")
    .render_as_string(hide_password=False)
)

from app.api.security import current_user  # noqa: E402
from app.infrastructure.database.session import engine, get_session  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.users.models import Role, User  # noqa: E402

if not (engine.url.database or "").endswith("_test"):
    raise RuntimeError("O banco de testes precisa apontar para um banco com sufixo _test")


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
def as_operator() -> Iterator[None]:
    """Um operador, sem passar pelo login: os testes de autenticacao estao em test_auth.py."""
    app.dependency_overrides[current_user] = lambda: User(username="operadora", role=Role.OPERATOR)
    yield
    app.dependency_overrides.clear()


@pytest.fixture
def client(session: Session, as_operator: None) -> Iterator[TestClient]:
    app.dependency_overrides[get_session] = lambda: session
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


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

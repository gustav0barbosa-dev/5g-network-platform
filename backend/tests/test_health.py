from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.infrastructure.database.session import get_session
from app.infrastructure.messaging import get_kafka_probe
from app.main import app


def test_liveness(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "UP"


def test_readiness_up(client):
    app.dependency_overrides[get_kafka_probe] = lambda: lambda: True
    assert client.get("/health/ready").json() == {
        "status": "UP",
        "database": "UP",
        "kafka": "UP",
        "workers": {},
    }


def test_readiness_returns_503_when_database_is_down(client):
    broken = create_engine(
        "postgresql+psycopg://nobody:x@127.0.0.1:1/none", connect_args={"connect_timeout": 1}
    )
    with Session(broken) as broken_session:
        app.dependency_overrides[get_session] = lambda: broken_session
        response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["database"] == "DOWN"

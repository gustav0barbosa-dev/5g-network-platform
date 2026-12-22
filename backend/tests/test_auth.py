from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient

from app import manage
from app.core import security
from app.core.config import settings
from app.infrastructure.database.session import get_session
from app.main import app
from app.modules.users.models import Role
from app.modules.users.service import create_user

LOGIN, ME, REGIONS = "/api/v1/auth/login", "/api/v1/auth/me", "/api/v1/regions"
PASSWORD = "senha-de-teste"


@pytest.fixture
def anonymous(session):
    """Sem a troca de usuario da fixture client: aqui a autenticacao e a de verdade."""
    app.dependency_overrides[get_session] = lambda: session
    for role in Role:
        create_user(session, role.value, PASSWORD, role)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client
    app.dependency_overrides.clear()


def login(client, username, password=PASSWORD):
    return client.post(LOGIN, data={"username": username, "password": password})


def headers(client, username):
    return {"Authorization": f"Bearer {login(client, username).json()['access_token']}"}


def test_login_and_me(anonymous):
    response = login(anonymous, "operator")
    assert response.status_code == 200
    assert response.json()["expires_in"] == settings.JWT_EXPIRES_MINUTES * 60
    me = anonymous.get(ME, headers=headers(anonymous, "operator"))
    assert me.json() == {"username": "operator", "role": "operator"}


def test_wrong_password_and_unknown_user_look_the_same(anonymous):
    wrong, unknown = login(anonymous, "operator", "outra-senha"), login(anonymous, "ninguem")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_reader_reads_and_does_not_write(anonymous):
    reader = headers(anonymous, "reader")
    assert anonymous.get(REGIONS, headers=reader).status_code == 200
    refused = anonymous.post(REGIONS, headers=reader, json={"name": "Centro", "state": "SP"})
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "forbidden"
    operator = headers(anonymous, "operator")
    assert (
        anonymous.post(REGIONS, headers=operator, json={"name": "Centro", "state": "SP"}).status_code == 201
    )


def token(**changes):
    content = {"sub": "operator", "exp": datetime.now(UTC) + timedelta(hours=1)} | changes
    return {name: value for name, value in content.items() if value is not None}


@pytest.mark.parametrize(
    "value",
    [
        jwt.encode(token(), "x" * 32, algorithm="HS256"),
        jwt.encode(token(exp=datetime.now(UTC) - timedelta(seconds=1)), security._SECRET, algorithm="HS256"),
        jwt.encode(token(exp=None), security._SECRET, algorithm="HS256"),
        jwt.encode(token(), "", algorithm="none"),
        jwt.encode(token(sub="excluido"), security._SECRET, algorithm="HS256"),
        "lixo",
    ],
    ids=["outra-chave", "expirado", "sem-validade", "sem-assinatura", "usuario-inexistente", "lixo"],
)
def test_bad_tokens(anonymous, value):
    response = anonymous.get(ME, headers={"Authorization": f"Bearer {value}"})
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["error"]["code"] == "unauthorized"


def test_every_route_requires_authentication(anonymous):
    """Le as rotas do OpenAPI: uma rota nova sem protecao faz este teste falhar."""
    public = {("post", LOGIN)}
    checked = 0
    for path, methods in app.openapi()["paths"].items():
        if not path.startswith("/api/"):
            continue
        for method in methods:
            if (method, path) in public:
                continue
            url = path.replace("{", "").replace("}", "")
            assert anonymous.request(method.upper(), url).status_code == 401, (method, path)
            checked += 1
    assert checked >= 25


def test_passwords_are_salted():
    first, second = security.hash_password(PASSWORD), security.hash_password(PASSWORD)
    assert first != second and PASSWORD not in first
    assert security.verify_password(PASSWORD, first) and not security.verify_password("x", first)


@pytest.fixture
def command(session, monkeypatch):
    class Same:
        def __enter__(self):
            return session

        def __exit__(self, *_):
            return None

    monkeypatch.setattr(manage, "SessionLocal", Same)
    return manage.main


def test_create_user_command(command, anonymous, monkeypatch, capsys):
    monkeypatch.setenv("USER_PASSWORD", PASSWORD)
    assert command(["create-user", "ana", "--role", "reader"]) == 0
    assert login(anonymous, "ana").status_code == 200
    assert command(["create-user", "ana", "--role", "reader"]) == 1
    assert "já existe" in capsys.readouterr().err
    assert command(["create-user", "Nome Inválido", "--role", "reader"]) == 1
    monkeypatch.setenv("USER_PASSWORD", "curta")
    assert command(["create-user", "bia", "--role", "reader"]) == 1


def test_ensure_users_keeps_the_existing_ones(command, anonymous, monkeypatch):
    monkeypatch.setattr(
        settings, "BOOTSTRAP_USERS", "operator:reader:outra-senha,novo:reader:com:dois-pontos"
    )
    assert command(["ensure-users"]) == 0
    assert login(anonymous, "operator").status_code == 200  # a senha anterior continua valendo
    assert login(anonymous, "novo", "com:dois-pontos").status_code == 200
    monkeypatch.setattr(settings, "BOOTSTRAP_USERS", "sem-senha")
    assert command(["ensure-users"]) == 1

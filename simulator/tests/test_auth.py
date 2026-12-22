import httpx
import pytest

from network_simulator.auth import ApiAuth
from network_simulator.errors import SimulatorError

URL = "http://api.test/api/v1"


class Server:
    def __init__(self) -> None:
        self.logins = 0
        self.valid = ""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/auth/login"):
            if b"password=certa" not in request.read():
                return httpx.Response(401)
            self.logins += 1
            self.valid = f"token-{self.logins}"
            return httpx.Response(200, json={"access_token": self.valid})
        allowed = request.headers.get("Authorization") == f"Bearer {self.valid}"
        return httpx.Response(200 if allowed else 401)


def client(server, password="certa"):
    auth = ApiAuth(URL, "servico", password)
    return httpx.Client(base_url=URL, auth=auth, transport=httpx.MockTransport(server))


def test_logs_in_once_and_again_when_the_token_expires():
    server = Server()
    with client(server) as api:
        assert [api.get("/cells").status_code for _ in range(3)] == [200] * 3
        assert server.logins == 1
        server.valid = "outro"
        assert api.get("/cells").status_code == 200
        assert server.logins == 2


def test_wrong_password_is_explained():
    with client(Server(), "errada") as api, pytest.raises(SimulatorError, match="API_USER"):
        api.get("/cells")


def test_credentials_come_from_the_environment(monkeypatch):
    monkeypatch.delenv("API_USER", raising=False)
    assert ApiAuth.from_environment(URL) is None
    monkeypatch.setenv("API_USER", "servico")
    monkeypatch.setenv("API_PASSWORD", "certa")
    assert ApiAuth.from_environment(URL) is not None

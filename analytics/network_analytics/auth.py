"""Login na API com o usuario de API_USER e API_PASSWORD. O token e renovado quando deixa de valer."""

import os
from collections.abc import Generator

import httpx

from network_analytics.errors import AnalyticsError


class ApiAuth(httpx.Auth):
    requires_response_body = True

    def __init__(self, api_url: str, username: str, password: str) -> None:
        self._login = f"{api_url.rstrip('/')}/auth/login"
        self._credentials = {"username": username, "password": password}
        self._token: str | None = None

    @classmethod
    def from_environment(cls, api_url: str) -> "ApiAuth | None":
        """None sem as variaveis: a API responde 401 e explica."""
        username, password = os.environ.get("API_USER"), os.environ.get("API_PASSWORD")
        return cls(api_url, username, password) if username and password else None

    def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response, None]:
        fresh = self._token is None
        if fresh:
            yield from self._authenticate()
        request.headers["Authorization"] = f"Bearer {self._token}"
        response = yield request
        if response.status_code == 401 and not fresh:
            yield from self._authenticate()
            request.headers["Authorization"] = f"Bearer {self._token}"
            yield request

    def _authenticate(self) -> Generator[httpx.Request, httpx.Response, None]:
        response = yield httpx.Request("POST", self._login, data=self._credentials)
        if response.status_code == 401:
            raise AnalyticsError("A API recusou o usuário de API_USER e API_PASSWORD")
        if response.is_success:
            self._token = response.json()["access_token"]
        else:
            raise httpx.HTTPStatusError(
                f"login respondeu {response.status_code}", request=response.request, response=response
            )

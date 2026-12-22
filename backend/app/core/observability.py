"""Id de requisicao, log de acesso e metricas de requisicoes da API (formato Prometheus, em /metrics)."""

import logging
import re
import time
import uuid

from prometheus_client import Counter, Histogram
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logging import request_id

logger = logging.getLogger("app.access")

HEADER = "x-request-id"
# Um id vindo de fora so e aceito se nao puder estragar o log.
VALID_ID = re.compile(r"[A-Za-z0-9._-]{1,128}")
UNMATCHED = "nenhuma"
# Sondas de saude e coleta de metricas: a cada poucos segundos, so poluiriam o log.
QUIET_PATHS = ("/health", "/metrics")

REQUESTS = Counter(
    "http_requests_total",
    "Requisicoes atendidas, pela rota (o modelo do caminho)",
    ["method", "route", "status"],
)
LATENCY = Histogram(
    "http_request_duration_seconds",
    "Tempo de resposta, pela rota",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
)


def route_template(scope: Scope) -> str:
    """O modelo completo do caminho (/api/v1/regions/{region_id}), para o rotulo nao crescer sem limite.

    Com routers incluidos, o FastAPI deixa no scope a rota com o modelo relativo ao router dela; o prefixo
    sai do caminho real, que tem os mesmos segmentos no comeco.
    """
    template = getattr(scope.get("route"), "path", None)
    if template is None:
        return UNMATCHED
    own = [part for part in template.split("/") if part]
    actual = [part for part in scope["path"].split("/") if part]
    if len(own) > len(actual) or ":path}" in template:
        return template
    return "/" + "/".join(actual[: len(actual) - len(own)] + own)


class RequestContextMiddleware:
    """Em ASGI puro: um BaseHTTPMiddleware atrasaria as respostas em streaming."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = Headers(scope=scope).get(HEADER)
        current = incoming if incoming and VALID_ID.fullmatch(incoming) else uuid.uuid4().hex
        # Sem reset: o tratador de erro nao tratado roda por fora deste middleware e tambem registra o id.
        # Cada requisicao tem o seu contexto, entao o valor nao passa para a seguinte.
        request_id.set(current)
        status = 500
        started = time.perf_counter()

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message["headers"] = [*message.get("headers", []), (HEADER.encode(), current.encode())]
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            seconds = time.perf_counter() - started
            route = route_template(scope)
            method = scope["method"]
            REQUESTS.labels(method, route, str(status)).inc()
            LATENCY.labels(method, route).observe(seconds)
            level = logging.DEBUG if scope["path"].startswith(QUIET_PATHS) else logging.INFO
            logger.log(
                level,
                "%s %s %d %.1f ms",
                method,
                scope["path"],
                status,
                seconds * 1000,
                extra={
                    "method": method,
                    "route": route,
                    "status": status,
                    "duration_ms": round(seconds * 1000, 1),
                },
            )

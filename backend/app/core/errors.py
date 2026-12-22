"""Erros de dominio e formato unico de resposta de erro da API.

Toda resposta de erro tem o formato:
    {"error": {"code": "...", "message": "...", "details": [...]}}
"""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.core.logging import request_id

logger = logging.getLogger(__name__)


class DomainError(Exception):
    status_code = 400
    code = "domain_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class UnauthorizedError(DomainError):
    status_code = 401
    code = "unauthorized"


class ForbiddenError(DomainError):
    status_code = 403
    code = "forbidden"


class NotFoundError(DomainError):
    status_code = 404
    code = "not_found"


class ConflictError(DomainError):
    status_code = 409
    code = "conflict"


class ServiceUnavailableError(DomainError):
    status_code = 503
    code = "service_unavailable"


class InvalidInputError(DomainError):
    status_code = 422
    code = "validation_error"


class InvalidFileError(DomainError):
    status_code = 422
    code = "invalid_file"


class PayloadTooLargeError(DomainError):
    status_code = 413
    code = "payload_too_large"


def _response(status: int, code: str, message: str, details: list[dict] | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message, "details": details or []}},
    )


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def handle_domain_error(_: Request, exc: DomainError) -> JSONResponse:
        response = _response(exc.status_code, exc.code, exc.message)
        if exc.status_code == 401:
            response.headers["WWW-Authenticate"] = "Bearer"
        return response

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {"field": ".".join(str(part) for part in err["loc"]), "message": err["msg"]}
            for err in exc.errors()
        ]
        return _response(422, "validation_error", "Dados de entrada inválidos", details)

    @app.exception_handler(HTTPException)
    async def handle_http_error(_: Request, exc: HTTPException) -> JSONResponse:
        response = _response(exc.status_code, "http_error", str(exc.detail))
        response.headers.update(exc.headers or {})
        return response

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        # O detalhe vai para o log; o cliente nao recebe informacao interna.
        logger.exception("Erro não tratado em %s %s", request.method, request.url.path, exc_info=exc)
        response = _response(500, "internal_error", "Erro interno do servidor")
        # Esta resposta sai por fora do middleware do id: o cliente precisa dele para achar o log do erro.
        if current := request_id.get():
            response.headers["X-Request-ID"] = current
        return response

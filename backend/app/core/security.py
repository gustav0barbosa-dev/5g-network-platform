"""Senhas com scrypt e tokens JWT assinados pela propria API."""

import base64
import hashlib
import hmac
import logging
import os
import secrets
from datetime import UTC, datetime, timedelta

import jwt

from app.core.config import settings
from app.core.errors import UnauthorizedError

logger = logging.getLogger(__name__)

ALGORITHM = "HS256"
N, R, P = 2**14, 8, 1

if not settings.JWT_SECRET:
    # Um segredo padrao em repositorio publico deixaria qualquer um assinar tokens.
    logger.warning("JWT_SECRET não definido: usando um segredo aleatório, e os tokens caem ao reiniciar")
_SECRET = settings.JWT_SECRET or secrets.token_hex(32)


def _derive(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=N, r=R, p=P)


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    return "$".join(base64.b64encode(part).decode() for part in (salt, _derive(password, salt)))


def verify_password(password: str, stored: str | None) -> bool:
    if stored is None:
        _derive(password, b"0" * 16)
        return False
    salt, expected = (base64.b64decode(part) for part in stored.split("$"))
    return hmac.compare_digest(_derive(password, salt), expected)


def create_token(username: str) -> str:
    expires = datetime.now(UTC) + timedelta(minutes=settings.JWT_EXPIRES_MINUTES)
    return jwt.encode({"sub": username, "exp": expires}, _SECRET, algorithm=ALGORITHM)


def read_token(token: str) -> tuple[str, datetime]:
    """(usuario, validade)."""
    try:
        content = jwt.decode(token, _SECRET, algorithms=[ALGORITHM], options={"require": ["sub", "exp"]})
    except jwt.InvalidTokenError as exc:
        raise UnauthorizedError("Sessão inválida ou expirada. Entre novamente") from exc
    return content["sub"], datetime.fromtimestamp(content["exp"], UTC)

"""Quem pode o que. Vale para o roteador inteiro: uma rota nova ja nasce protegida."""

from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordBearer

from app.core.errors import ForbiddenError, UnauthorizedError
from app.core.security import read_token
from app.infrastructure.database.session import SessionDep
from app.modules.users.models import Role, User
from app.modules.users.service import find_user

oauth2 = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)
READ_METHODS = {"GET", "HEAD", "OPTIONS"}


def current_user(token: Annotated[str | None, Depends(oauth2)], session: SessionDep) -> User:
    if token is None:
        raise UnauthorizedError("Autenticação necessária")
    # O papel vem do banco, e nao do token: excluir um usuario ou mudar o papel vale na hora.
    user = find_user(session, read_token(token)[0])
    if user is None:
        raise UnauthorizedError("Sessão inválida ou expirada. Entre novamente")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def authorize(request: Request, user: CurrentUser) -> None:
    """Leitura para qualquer papel; todo o resto, so para o operador."""
    if request.method not in READ_METHODS and user.role != Role.OPERATOR:
        raise ForbiddenError("Esta ação exige o papel de operador")

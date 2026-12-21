from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.security import OAuth2PasswordRequestForm

from app.api.security import CurrentUser
from app.core.config import settings
from app.core.security import create_token
from app.infrastructure.database.session import SessionDep
from app.modules.users import service
from app.modules.users.schemas import TokenRead, UserRead

router = APIRouter(prefix="/auth", tags=["Autenticação"])


@router.post("/login", response_model=TokenRead, summary="Trocar usuário e senha por um token")
def login(form: Annotated[OAuth2PasswordRequestForm, Depends()], session: SessionDep):
    user = service.authenticate(session, form.username, form.password)
    return TokenRead(
        access_token=create_token(user.username),
        token_type="bearer",
        expires_in=settings.JWT_EXPIRES_MINUTES * 60,
    )


@router.get("/me", response_model=UserRead, summary="Usuário do token")
def me(user: CurrentUser):
    return user

import re

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, InvalidInputError, UnauthorizedError
from app.core.security import hash_password, verify_password
from app.modules.users.models import Role, User

USERNAME = re.compile(r"[a-z0-9._-]{3,50}")
MIN_PASSWORD = 8


def find_user(session: Session, username: str) -> User | None:
    return session.scalar(select(User).where(User.username == username))


def authenticate(session: Session, username: str, password: str) -> User:
    user = find_user(session, username)
    # O mesmo trabalho e a mesma resposta quando o usuario nao existe: nem o tempo diz quais nomes existem.
    if not verify_password(password, user.password_hash if user else None):
        raise UnauthorizedError("Usuário ou senha inválidos")
    return user


def create_user(session: Session, username: str, password: str, role: Role) -> User:
    if not USERNAME.fullmatch(username):
        raise InvalidInputError("Usuário: de 3 a 50 letras minúsculas, números, ponto, hífen ou sublinhado")
    if len(password) < MIN_PASSWORD:
        raise InvalidInputError(f"A senha precisa ter pelo menos {MIN_PASSWORD} caracteres")
    user = User(username=username, password_hash=hash_password(password), role=role)
    session.add(user)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise ConflictError(f"Usuário {username} já existe") from exc
    return user

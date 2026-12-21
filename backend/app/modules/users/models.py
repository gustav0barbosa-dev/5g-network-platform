from enum import StrEnum

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base, EntityMixin, string_enum


class Role(StrEnum):
    READER = "reader"
    OPERATOR = "operator"


class User(EntityMixin, Base):
    """Criado somente por `python -m app.manage`: a API nao tem cadastro."""

    __tablename__ = "users"

    username: Mapped[str] = mapped_column(String(50), unique=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    role: Mapped[Role] = mapped_column(string_enum(Role, "role"))

"""Criacao de usuarios.

python -m app.manage create-user ana --role operator     # pergunta a senha
python -m app.manage ensure-users                        # os de BOOTSTRAP_USERS que ainda nao existem
"""

import argparse
import getpass
import os
import sys

from app.core.config import settings
from app.core.errors import DomainError
from app.infrastructure.database.session import SessionLocal
from app.modules.users.models import Role
from app.modules.users.service import create_user, find_user


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.manage")
    commands = parser.add_subparsers(required=True)
    create = commands.add_parser("create-user", help="senha em USER_PASSWORD ou digitada")
    create.add_argument("username")
    create.add_argument("--role", type=Role, choices=list(Role), required=True)
    create.set_defaults(run=_create)
    commands.add_parser("ensure-users", help="cria os de BOOTSTRAP_USERS").set_defaults(run=_ensure)
    options = parser.parse_args(arguments)
    try:
        options.run(options)
    except (DomainError, ValueError) as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1
    return 0


def _create(options: argparse.Namespace) -> None:
    password = os.environ.get("USER_PASSWORD") or getpass.getpass("Senha: ")
    with SessionLocal() as session:
        create_user(session, options.username, password, options.role)
    print(f"Usuário {options.username} criado, papel {options.role}")


def _ensure(_: argparse.Namespace) -> None:
    """Quem ja existe fica como esta, inclusive a senha."""
    with SessionLocal() as session:
        for item in filter(None, settings.BOOTSTRAP_USERS.split(",")):
            try:
                username, role, password = item.strip().split(":", 2)
            except ValueError:
                raise ValueError("BOOTSTRAP_USERS: use usuario:papel:senha, separados por vírgula") from None
            if find_user(session, username) is None:
                create_user(session, username, password, Role(role))
                print(f"Usuário {username} criado, papel {role}")


if __name__ == "__main__":
    raise SystemExit(main())

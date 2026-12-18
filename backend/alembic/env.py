from sqlalchemy import create_engine

from alembic import context
from app.core.config import settings
from app.core.logging import configure_logging
from app.infrastructure.database.models import Base

configure_logging(settings.LOG_LEVEL)


def run(**options) -> None:
    context.configure(target_metadata=Base.metadata, **options)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run(url=settings.DATABASE_URL, literal_binds=True, dialect_opts={"paramstyle": "named"})
else:
    with create_engine(settings.DATABASE_URL).connect() as connection:
        run(connection=connection)

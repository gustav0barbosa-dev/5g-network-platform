from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.modules.workers.models import WorkerHeartbeat
from app.modules.workers.schemas import WorkerRead


def beat(session: Session, name: str, started_at: datetime, details: dict[str, Any]) -> WorkerRead:
    """Grava o sinal com a hora do banco: o relogio de quem envia nao entra na conta de quem esta parado."""
    now = func.clock_timestamp()
    statement = insert(WorkerHeartbeat).values(name=name, started_at=started_at, beat_at=now, details=details)
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[WorkerHeartbeat.name],
            set_={
                "started_at": statement.excluded.started_at,
                "beat_at": now,
                "details": statement.excluded.details,
            },
        )
    )
    session.commit()
    return next(item for item in list_workers(session) if item.name == name)


def list_workers(session: Session) -> list[WorkerRead]:
    age = func.extract("epoch", func.clock_timestamp() - WorkerHeartbeat.beat_at)
    rows = session.execute(select(WorkerHeartbeat, age).order_by(WorkerHeartbeat.name)).all()
    return [
        WorkerRead(
            name=row.name,
            started_at=row.started_at,
            beat_at=row.beat_at,
            age_seconds=max(float(seconds), 0.0),
            alive=float(seconds) <= settings.WORKER_STALE_SECONDS,
            details=row.details,
        )
        for row, seconds in rows
    ]

"""Novidades para o painel, por Server-Sent Events.

Quem grava anomalias e incidentes sao outros processos, e por isso a API consulta o banco. now() e a hora do
inicio da transacao: uma gravacao demorada aparece com hora antiga. Cada consulta volta OVERLAP no tempo e
descarta o que ja enviou.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.modules.analyses.models import Anomaly, RiskAssessment
from app.modules.cells.models import Cell
from app.modules.incidents.models import Incident

POLL_SECONDS = 1.0
HEARTBEAT_SECONDS = 15
OVERLAP = timedelta(seconds=30)
LIMIT = 200

Event = tuple[str, dict[str, Any]]


class ChangeFeed:
    def __init__(self, since: datetime) -> None:
        self._cursor = self._floor = since
        self._seen: dict[tuple, datetime] = {}

    def poll(self, session: Session) -> list[Event]:
        """O que mudou desde a consulta anterior, em ordem. Nada anterior a `since`."""
        after = max(self._cursor - OVERLAP, self._floor)
        now = session.scalar(select(func.now()))
        found = []
        alerts = session.execute(
            select(RiskAssessment, Anomaly.analysis_run_id, Anomaly.cell_id, Cell.cell_code)
            .join(Anomaly, Anomaly.id == RiskAssessment.anomaly_id)
            .join(Cell, Cell.id == Anomaly.cell_id)
            .where(RiskAssessment.created_at > after)
            .order_by(RiskAssessment.created_at.desc())
            .limit(LIMIT)
        )
        for item, analysis_id, cell_id, cell_code in alerts:
            content = {
                "id": item.anomaly_id,
                "stage": item.stage,
                "classification": item.classification,
                "severity": item.severity,
                "score": item.score,
                "analysis_run_id": analysis_id,
                "cell_id": cell_id,
                "cell_code": cell_code,
            }
            found.append((item.created_at, ("alert", item.id), content))
        incidents = session.execute(
            select(Incident, Cell.cell_code)
            .join(Cell, Cell.id == Incident.cell_id)
            .where(Incident.updated_at > after)
            .order_by(Incident.updated_at.desc())
            .limit(LIMIT)
        )
        for item, cell_code in incidents:
            content = {
                "id": item.id,
                "status": item.status,
                "classification": item.classification,
                "severity": item.severity,
                "score": item.risk_score,
                "analysis_run_id": item.analysis_run_id,
                "cell_id": item.cell_id,
                "cell_code": cell_code,
                "is_new": item.created_at == item.updated_at,
            }
            found.append((item.updated_at, ("incident", item.id, item.updated_at), content))
        new = sorted((entry for entry in found if entry[1] not in self._seen), key=lambda entry: entry[0])
        self._seen |= {key: when for when, key, _ in new}
        self._seen = {key: when for key, when in self._seen.items() if when > now - 2 * OVERLAP}
        self._cursor = now
        return [(key[0], content) for _, key, content in new]


async def event_stream(
    open_session: Callable[[], Any], expires: datetime, *, poll_seconds: float = POLL_SECONDS
) -> AsyncIterator[str]:
    """Termina quando o token vence: o painel reconecta com outro, ou volta ao login."""

    def poll(feed: ChangeFeed | None) -> tuple[ChangeFeed, list[Event]]:
        # Uma conexao por consulta, e nao uma por painel aberto.
        with open_session() as session:
            feed = feed or ChangeFeed(session.scalar(select(func.now())))
            return feed, feed.poll(session)

    feed, _ = await run_in_threadpool(poll, None)
    yield format_event("ready", {})
    quiet = 0.0
    while datetime.now(UTC) < expires:
        await asyncio.sleep(poll_seconds)
        quiet += poll_seconds
        feed, events = await run_in_threadpool(poll, feed)
        for name, content in events:
            yield format_event(name, content)
            quiet = 0.0
        if quiet >= HEARTBEAT_SECONDS:
            quiet = 0.0
            yield ": ativo\n\n"  # mantem proxies abertos e revela quem ja desconectou


def format_event(name: str, content: dict[str, Any]) -> str:
    return f"event: {name}\ndata: {json.dumps(content, default=str, ensure_ascii=False)}\n\n"

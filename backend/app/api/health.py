import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.infrastructure.database.session import SessionDep
from app.infrastructure.messaging import KafkaProbeDep
from app.modules.workers.service import list_workers

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/health", tags=["Saúde"])


@router.get("", summary="O processo está no ar")
def liveness():
    return {"status": "UP", "service": settings.APP_NAME}


@router.get(
    "/ready",
    summary="O serviço consegue atender: banco, Kafka e processos de fundo",
    description=(
        "503 (DOWN) só sem o banco, porque sem ele a API não atende nada. Kafka inacessível ou processo de "
        "fundo sem sinal há mais que WORKER_STALE_SECONDS dão 200 com status DEGRADED: as consultas seguem "
        "funcionando, e quem espera a API ficar pronta não fica preso a um worker que depende dela."
    ),
)
def readiness(session: SessionDep, kafka_reachable: KafkaProbeDep):
    try:
        session.execute(text("SELECT 1"))
        workers = {item.name: "UP" if item.alive else "STALE" for item in list_workers(session)}
    except SQLAlchemyError:
        logger.exception("Banco de dados inacessível")
        return JSONResponse(status_code=503, content={"status": "DOWN", "database": "DOWN"})
    kafka = "UP" if kafka_reachable() else "DOWN"
    healthy = kafka == "UP" and all(state == "UP" for state in workers.values())
    return {"status": "UP" if healthy else "DEGRADED", "database": "UP", "kafka": kafka, "workers": workers}

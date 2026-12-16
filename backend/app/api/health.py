import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.infrastructure.database.session import SessionDep

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/health", tags=["Saúde"])


@router.get("", summary="O processo está no ar")
def liveness():
    return {"status": "UP", "service": settings.APP_NAME}


@router.get("/ready", summary="O serviço consegue atender (banco acessível)")
def readiness(session: SessionDep):
    try:
        session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        logger.exception("Banco de dados inacessível")
        return JSONResponse(status_code=503, content={"status": "DOWN", "database": "DOWN"})
    return {"status": "UP", "database": "UP"}

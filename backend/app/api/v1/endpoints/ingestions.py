import uuid
from typing import Annotated

from fastapi import APIRouter, Query, UploadFile, status

from app.infrastructure.database.session import SessionDep
from app.modules.ingestions import service
from app.modules.ingestions.schemas import IngestionRead, IngestionResult, RejectionRead

router = APIRouter(prefix="/ingestions", tags=["Ingestão"])

Limit = Annotated[int, Query(ge=1, le=500)]
Offset = Annotated[int, Query(ge=0, le=1_000_000)]


@router.post(
    "",
    response_model=IngestionResult,
    status_code=status.HTTP_201_CREATED,
    summary="Importar métricas de um arquivo CSV ou Parquet",
)
def create_ingestion(file: UploadFile, session: SessionDep):
    return service.ingest_file(session, file.filename or "", file.file)


@router.get("", response_model=list[IngestionRead], summary="Listar ingestões, mais recentes primeiro")
def list_ingestions(session: SessionDep, limit: Limit = 100, offset: Offset = 0):
    return service.list_batches(session, limit=limit, offset=offset)


@router.get("/{batch_id}", response_model=IngestionRead, summary="Buscar ingestão")
def get_ingestion(batch_id: uuid.UUID, session: SessionDep):
    return service.get_batch(session, batch_id)


@router.get(
    "/{batch_id}/rejections", response_model=list[RejectionRead], summary="Listar motivos de rejeição"
)
def list_rejections(batch_id: uuid.UUID, session: SessionDep, limit: Limit = 100, offset: Offset = 0):
    return service.list_rejections(session, batch_id, limit=limit, offset=offset)

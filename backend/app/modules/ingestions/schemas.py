import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class IngestionResult(BaseModel):
    """total_rows = accepted + duplicated + rejected"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    total_rows: int
    accepted: int
    duplicated: int
    rejected: int


class IngestionRead(IngestionResult):
    file_sha256: str
    created_at: datetime


class RejectionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    row_number: int
    code: str
    field: str | None
    message: str
    raw_data: dict[str, Any]

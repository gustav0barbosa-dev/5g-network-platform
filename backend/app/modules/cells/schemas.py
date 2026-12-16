import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.modules.cells.models import CellStatus, Technology
from app.modules.regions.schemas import RegionRead

CellCode = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9-]+$", min_length=3, max_length=50)]


class CellWrite(BaseModel):
    """Corpo de criacao (POST) e de substituicao completa (PUT)."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "cell_code": "CELL-001",
                "region_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
                "technology": "5G",
                "band": "n78",
                "status": "ONLINE",
                "latitude": -23.5505,
                "longitude": -46.6333,
                "max_capacity": 1000,
            }
        }
    )

    cell_code: CellCode
    region_id: uuid.UUID
    technology: Technology
    band: Annotated[str, StringConstraints(max_length=10)] | None = None
    status: CellStatus
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    max_capacity: int | None = Field(default=None, ge=0, le=2_147_483_647)


class CellStatusUpdate(BaseModel):
    status: CellStatus


class CellRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    cell_code: str
    region: RegionRead
    technology: Technology
    band: str | None
    status: CellStatus
    latitude: float
    longitude: float
    max_capacity: int | None
    created_at: datetime
    updated_at: datetime


class CellStats(BaseModel):
    total: int
    online: int
    attention: int
    critical: int
    offline: int

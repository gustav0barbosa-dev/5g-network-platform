import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.modules.analyses.models import Classification, Severity
from app.modules.analyses.schemas import AnomalyRead
from app.modules.incidents.models import Actor, IncidentEventType, IncidentStatus
from app.modules.simulations.schemas import _check_storable


class IncidentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    analysis_run_id: uuid.UUID
    cell_id: uuid.UUID
    cell_code: str
    region_id: uuid.UUID
    classification: Classification
    status: IncidentStatus
    severity: Severity
    risk_score: float
    opened_at: datetime = Field(description="Tempo dos dados")
    closed_at: datetime | None


class IncidentEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    sequence: int
    event_type: IncidentEventType
    from_status: IncidentStatus | None
    to_status: IncidentStatus | None
    occurred_at: datetime = Field(description="Tempo dos dados para o sistema; tempo real para o operador")
    actor: Actor
    note: str | None
    details: dict[str, Any]


class IncidentDetail(IncidentRead):
    anomalies: list[AnomalyRead]
    events: list[IncidentEventRead]


class IncidentStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: IncidentStatus
    note: Annotated[str, Field(min_length=1, max_length=2000), AfterValidator(_check_storable)] | None = None

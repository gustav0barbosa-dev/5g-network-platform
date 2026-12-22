import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from app.modules.cells.schemas import CellCode
from app.modules.live.models import SessionStatus
from app.modules.simulations.models import SimulationEventType
from app.modules.simulations.schemas import UtcDatetime, _check_storable


class SessionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=80),
        AfterValidator(_check_storable),
    ] = "Demonstração"
    speed: float = Field(default=60, ge=1, le=600, description="Quantas vezes mais rápido que o tempo real")
    hours: float = Field(default=24, ge=1, le=72, description="Duração, em horas simuladas")


class SessionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    speed: float
    hours: float
    status: SessionStatus
    responding: bool = Field(description="False: ativa, mas sem notícia do simulador há mais de 30 segundos")
    requested_by: str
    simulation_run_id: uuid.UUID | None
    analysis_run_id: uuid.UUID | None = Field(description="A partir do primeiro alerta, ou do fim")
    cell_codes: list[str] = Field(description="Células da rede simulada")
    data_time: datetime | None = Field(description="Instante da última medição enviada")
    sent: int
    message: str | None
    created_at: datetime
    updated_at: datetime


class InjectionCreate(BaseModel):
    """Degradacao a partir da proxima medicao."""

    model_config = ConfigDict(extra="forbid")

    cell_code: CellCode
    event_type: SimulationEventType
    severity: float = Field(gt=0, le=1, allow_inf_nan=False)
    duration_minutes: int = Field(ge=10, le=720, description="Minutos simulados")


class ProgressUpdate(BaseModel):
    """Aviso do simulador."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["RUNNING", "STOPPED", "COMPLETED", "FAILED"]
    simulation_run_id: uuid.UUID | None = None
    cell_codes: list[CellCode] | None = Field(default=None, max_length=1000)
    data_time: UtcDatetime | None = None
    sent: int | None = Field(default=None, ge=0, le=2_147_483_647)
    message: Annotated[str, Field(max_length=2000), AfterValidator(_check_storable)] | None = None

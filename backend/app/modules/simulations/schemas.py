import math
import uuid
from datetime import datetime
from typing import Annotated, Any, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)

from app.modules.cells.schemas import CellCode
from app.modules.metrics.contracts import NetworkMetricEvent
from app.modules.simulations.models import SimulationEventType

# Mesmas regras de data do contrato de metricas: fuso obrigatorio, numeros rejeitados, normalizacao para UTC.
UtcDatetime = Annotated[
    AwareDatetime,
    BeforeValidator(NetworkMetricEvent.reject_numeric_timestamp),
    AfterValidator(NetworkMetricEvent.normalize_to_utc),
]


def _check_storable(value: Any) -> Any:
    """TEXT e JSONB nao guardam NaN, infinito, caractere nulo nem texto que nao seja Unicode valido."""
    if isinstance(value, dict):
        for key, item in value.items():
            _check_storable(key)
            _check_storable(item)
    elif isinstance(value, list):
        for item in value:
            _check_storable(item)
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("NaN e infinito não são aceitos")
    elif isinstance(value, str) and ("\x00" in value or not _is_unicode(value)):
        raise ValueError("texto com caracteres que não podem ser gravados")
    return value


def _is_unicode(value: str) -> bool:
    try:
        value.encode()
    except UnicodeEncodeError:
        return False
    return True


class SimulationEventCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    cell_code: CellCode
    event_type: SimulationEventType
    severity: float = Field(gt=0, le=1, allow_inf_nan=False)
    started_at: UtcDatetime = Field(description="Início, inclusivo")
    ended_at: UtcDatetime = Field(description="Fim, exclusivo")

    @model_validator(mode="after")
    def check_period(self) -> Self:
        if self.ended_at <= self.started_at:
            raise ValueError("ended_at deve ser posterior a started_at")
        return self


class SimulationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID = Field(description="Gerado na origem; reenviar o mesmo conteúdo não duplica")
    scenario: Annotated[str, Field(min_length=1, max_length=100), AfterValidator(_check_storable)]
    parameters: Annotated[dict[str, Any], AfterValidator(_check_storable)]
    started_at: UtcDatetime = Field(description="Início do período simulado, e não da execução do simulador")
    finished_at: UtcDatetime = Field(description="Fim do período simulado, exclusivo")
    events: list[SimulationEventCreate] = Field(max_length=10_000, description="Gabarito")

    @model_validator(mode="after")
    def check_consistency(self) -> Self:
        if self.finished_at <= self.started_at:
            raise ValueError("finished_at deve ser posterior a started_at")
        if len({event.id for event in self.events}) != len(self.events):
            raise ValueError("há eventos com id repetido")
        for event in self.events:
            if event.started_at < self.started_at or event.ended_at > self.finished_at:
                raise ValueError(f"evento {event.id} fora do período da simulação")
        return self


class SimulationEventsAppend(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[SimulationEventCreate] = Field(min_length=1, max_length=100)


class SimulationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    scenario: str
    parameters: dict[str, Any]
    started_at: datetime = Field(description="Início do período simulado")
    finished_at: datetime | None = Field(description="Fim do período simulado, exclusivo")
    created_at: datetime


class SimulationEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    cell_id: uuid.UUID
    cell_code: str
    event_type: SimulationEventType
    severity: float
    started_at: datetime
    ended_at: datetime

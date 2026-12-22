from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.modules.analyses.schemas import ModelVersionCreate
from app.modules.cells.schemas import CellCode

GROUPS = 48
Indicator = Literal[
    "rsrp",
    "sinr",
    "throughput_dl",
    "throughput_ul",
    "latency_ms",
    "packet_loss",
    "prb_utilization",
    "active_connections",
    "handover_success_rate",
]
Value = Annotated[float, Field(allow_inf_nan=False)] | None
Scale = Annotated[float, Field(gt=0, allow_inf_nan=False)] | None


def _check_timezone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (KeyError, ValueError, OSError) as exc:
        raise ValueError(f"fuso desconhecido: {value!r}") from exc
    return value


class CellReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cell_code: CellCode
    median: dict[Indicator, Annotated[list[Value], Field(min_length=GROUPS, max_length=GROUPS)]]
    scale: dict[Indicator, Annotated[list[Scale], Field(min_length=GROUPS, max_length=GROUPS)]]


class SeasonalReferenceCreate(BaseModel):
    """Cada indicador tem 48 valores: 24 horas de dia util e 24 de fim de semana."""

    model_config = ConfigDict(extra="forbid")

    model_version: ModelVersionCreate
    timezone: Annotated[str, Field(max_length=50), AfterValidator(_check_timezone)]
    cells: list[CellReference] = Field(min_length=1, max_length=1000)


class SeasonalReferenceSaved(BaseModel):
    cells: int

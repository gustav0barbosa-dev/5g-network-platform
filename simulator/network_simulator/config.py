"""Configuracao de um dataset, lida de YAML e validada antes de gerar qualquer coisa."""

from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Self
from zoneinfo import ZoneInfo

import yaml
from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from network_simulator.errors import SimulatorError


def _reject_numeric(value: object) -> object:
    # Como no contrato de metricas: o Pydantic leria numeros como segundos desde 1970.
    try:
        float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return value
    raise ValueError("data numérica não é aceita; use ISO 8601 com fuso")


def _to_utc(value: datetime) -> datetime:
    try:
        return value.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError("data fora do intervalo representável em UTC") from exc


UtcDatetime = Annotated[AwareDatetime, BeforeValidator(_reject_numeric), AfterValidator(_to_utc)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class RegionConfig(StrictModel):
    name: str = Field(min_length=1, max_length=100)
    state: str = Field(pattern=r"^[A-Z]{2}$")
    latitude: float = Field(default=-23.55, ge=-89, le=89, description="Centro das células")
    longitude: float = Field(default=-46.63, ge=-179, le=179)


class CellsConfig(StrictModel):
    count: int = Field(ge=1, le=1000)
    prefix: str = Field(pattern=r"^[A-Z0-9-]+$", min_length=1, max_length=40)

    @property
    def codes(self) -> list[str]:
        return [f"{self.prefix}-{number:03d}" for number in range(1, self.count + 1)]


class EventType(StrEnum):
    CONGESTION = "congestion"
    INTERFERENCE = "interference"
    OUTAGE = "outage"
    BACKHAUL_DEGRADATION = "backhaul_degradation"


Severity = Annotated[float, Field(gt=0, le=1)]


class ExplicitEvent(StrictModel):
    """Degradacao em [started_at, ended_at), alinhada ao intervalo de medicao."""

    cell_code: str
    event_type: EventType
    severity: Severity
    started_at: UtcDatetime
    ended_at: UtcDatetime

    @model_validator(mode="after")
    def check_period(self) -> Self:
        if self.ended_at <= self.started_at:
            raise ValueError("ended_at deve ser posterior a started_at")
        return self


class SeverityRange(StrictModel):
    min: Severity
    max: Severity

    @model_validator(mode="after")
    def check_order(self) -> Self:
        if self.min > self.max:
            raise ValueError("min maior que max")
        return self


class DurationRange(StrictModel):
    min: int = Field(gt=0)
    max: int = Field(gt=0)

    @model_validator(mode="after")
    def check_order(self) -> Self:
        if self.min > self.max:
            raise ValueError("min maior que max")
        return self


class RandomEvents(StrictModel):
    event_type: EventType
    # Por celula, e nao no total: assim, acrescentar celulas nao redistribui os eventos das existentes.
    count_per_cell: int = Field(ge=1, le=1000)
    severity: SeverityRange
    duration_minutes: DurationRange


class EventsConfig(StrictModel):
    explicit: tuple[ExplicitEvent, ...] = ()
    random: tuple[RandomEvents, ...] = ()

    @field_validator("explicit")
    @classmethod
    def normalize_order(cls, value: tuple[ExplicitEvent, ...]) -> tuple[ExplicitEvent, ...]:
        return tuple(sorted(value, key=lambda event: (event.cell_code, event.started_at)))


class MagnitudeRange(StrictModel):
    min: float = Field(gt=0)
    max: float = Field(gt=0, le=1000)

    @model_validator(mode="after")
    def check_order(self) -> Self:
        if self.min > self.max:
            raise ValueError("min maior que max")
        return self


class DisturbanceConfig(StrictModel):
    """Perturbacao normal, que nao e anomalia. A unidade da magnitude depende do tipo."""

    per_day: float = Field(gt=0, le=1440, description="Média por célula")
    magnitude: MagnitudeRange
    duration_minutes: DurationRange


class MissingConfig(StrictModel):
    fraction: float = Field(gt=0, le=0.5, description="Parcela das medições sem linha no arquivo")


class DisturbancesConfig(StrictModel):
    loss_spike: DisturbanceConfig | None = None  # pontos percentuais
    latency_spike: DisturbanceConfig | None = None  # ms
    sinr_dip: DisturbanceConfig | None = None  # dB, subtraidos
    traffic_surge: DisturbanceConfig | None = None  # fracao da capacidade
    missing: MissingConfig | None = None


class TrafficTrendConfig(StrictModel):
    """Mudanca gradual da demanda, que nao e anomalia e nao entra no gabarito: e o drift dos dados.

    A demanda e multiplicada por um fator que cresce em linha reta de 1, no inicio, ate 1 + change, no fim.
    """

    change: float = Field(gt=-0.9, le=3, description="Variação relativa da demanda no fim da simulação")


class SimulationConfig(StrictModel):
    scenario: str = Field(min_length=1, max_length=100)
    seed: int = Field(ge=0)
    start: UtcDatetime
    duration_days: int = Field(ge=1, le=366)
    interval_minutes: int = Field(ge=1, le=1440)
    timezone: str = "America/Sao_Paulo"
    region: RegionConfig
    cells: CellsConfig
    events: EventsConfig = EventsConfig()
    disturbances: DisturbancesConfig | None = None
    traffic_trend: TrafficTrendConfig | None = None

    @field_validator("start")
    @classmethod
    def check_start(cls, value: datetime) -> datetime:
        if value.second or value.microsecond:
            raise ValueError("start deve cair em um minuto exato")
        if value.year > 9000:
            raise ValueError("start distante demais")
        return value

    @field_validator("interval_minutes")
    @classmethod
    def check_interval(cls, value: int) -> int:
        if 1440 % value:
            raise ValueError("interval_minutes deve dividir o dia em partes iguais")
        return value

    @field_validator("timezone")
    @classmethod
    def check_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (KeyError, ValueError, OSError) as exc:
            raise ValueError(f"fuso desconhecido: {value!r}") from exc
        return value

    @model_validator(mode="after")
    def check_frequency(self) -> Self:
        if self.disturbances:
            for name, spec in self.disturbances:
                if isinstance(spec, DisturbanceConfig) and spec.per_day * self.interval_minutes > 1440:
                    raise ValueError(f"disturbances.{name}: per_day maior que o número de medições por dia")
        return self

    @property
    def interval(self) -> timedelta:
        return timedelta(minutes=self.interval_minutes)

    @property
    def steps(self) -> int:
        return self.duration_days * 1440 // self.interval_minutes

    @property
    def end(self) -> datetime:
        return self.start + timedelta(days=self.duration_days)


def load_config(path: Path) -> SimulationConfig:
    try:
        content = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise SimulatorError(f"Não foi possível ler {path}: {exc.strerror}") from exc
    except (yaml.YAMLError, ValueError) as exc:  # ValueError: data impossivel ou texto fora de UTF-8
        raise SimulatorError(f"YAML inválido em {path}: {exc}") from exc
    return parse_config(content, source=str(path))


def parse_config(content: object, source: str = "configuração") -> SimulationConfig:
    try:
        return SimulationConfig.model_validate(content)
    except ValidationError as exc:
        problems = [
            f"  {'.'.join(str(part) for part in error['loc']) or '(raiz)'}: {error['msg']}"
            for error in exc.errors()
        ]
        raise SimulatorError("\n".join([f"Configuração inválida em {source}:", *problems])) from exc

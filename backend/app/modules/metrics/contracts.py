"""Contrato canonico de metricas de rede (v1).

Unica porta de entrada de indicadores na plataforma: batch (CSV/Parquet) e streaming (Kafka) produzem este
mesmo evento. Unidades, limites e justificativas: docs/data-dictionary/network-metrics.md
"""

import uuid
from datetime import UTC
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.cells.schemas import CellCode

Percent = Annotated[float, Field(ge=0, le=100)]


class MetricSource(StrEnum):
    SIMULATOR = "simulator"
    BATCH = "batch"


class NetworkMetricEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    schema_version: Literal["1.0"] = "1.0"
    event_id: uuid.UUID = Field(description="Gerado na origem; chave de idempotência da ingestão")
    cell_code: CellCode
    timestamp: AwareDatetime = Field(description="Instante da medição, com fuso; normalizado para UTC")
    source: MetricSource
    simulation_run_id: uuid.UUID | None = Field(
        default=None, description="Obrigatório quando source=simulator"
    )

    rsrp: float | None = Field(default=None, ge=-156, le=-31, description="SS-RSRP médio, dBm")
    sinr: float | None = Field(default=None, ge=-23, le=40, description="SS-SINR médio, dB")
    throughput_dl: float | None = Field(default=None, ge=0, le=20_000, description="Mbps")
    throughput_ul: float | None = Field(default=None, ge=0, le=10_000, description="Mbps")
    latency_ms: float | None = Field(default=None, ge=0, le=10_000, description="Ida e volta, ms")
    packet_loss: Percent | None = Field(default=None, description="%")
    prb_utilization: Percent | None = Field(default=None, description="%")
    active_connections: int | None = Field(
        default=None, ge=0, le=2_147_483_647, description="Usuários conectados"
    )
    handover_success_rate: Percent | None = Field(
        default=None, description="%; nulo se não houve tentativa de handover na janela"
    )
    availability: Percent = Field(description="% do intervalo em que a célula esteve disponível")

    @field_validator("timestamp", mode="before")
    @classmethod
    def reject_numeric_timestamp(cls, value: object) -> object:
        # O Pydantic leria numeros como segundos desde 1970: "20261216" viraria 1970-08-23 sem nenhum aviso.
        try:
            float(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return value
        raise ValueError("timestamp numérico não é aceito; use ISO 8601 com fuso")

    @field_validator("timestamp")
    @classmethod
    def normalize_to_utc(cls, value: AwareDatetime) -> AwareDatetime:
        try:
            return value.astimezone(UTC)
        except OverflowError as exc:  # anos 1 e 9999, conforme o fuso
            raise ValueError("timestamp fora do intervalo representável em UTC") from exc

    @model_validator(mode="after")
    def check_consistency(self) -> Self:
        if self.source is MetricSource.SIMULATOR and self.simulation_run_id is None:
            raise ValueError("simulation_run_id é obrigatório quando source=simulator")
        # Celula fora do ar nao mede radio nem trafego: nulo e o valor correto, e nao zero.
        if self.availability > 0:
            missing = [name for name in REQUIRED_WHEN_AVAILABLE if getattr(self, name) is None]
            if missing:
                raise ValueError(f"indicadores obrigatórios com availability > 0: {', '.join(missing)}")
        return self


REQUIRED_WHEN_AVAILABLE = (
    "rsrp",
    "sinr",
    "throughput_dl",
    "throughput_ul",
    "latency_ms",
    "packet_loss",
    "prb_utilization",
    "active_connections",
)

import uuid
from datetime import datetime
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.analyses.schemas import ModelVersionCreate
from app.modules.model_monitoring.models import DriftKind, DriftMetric, EvaluationScope
from app.modules.simulations.schemas import UtcDatetime

Count = Annotated[int, Field(ge=0, le=10_000_000)]
Seconds = Annotated[float, Field(ge=0, le=86_400, allow_inf_nan=False)]
MAX_REPORTS = 200


class EvaluationCreate(BaseModel):
    """Contagens de uma analise em um escopo, com as definicoes de `event_metrics` do analytics."""

    model_config = ConfigDict(extra="forbid")

    scope: EvaluationScope
    period_start: UtcDatetime
    period_end: UtcDatetime
    cells: Annotated[int, Field(ge=1, le=100_000)]
    cell_days: Annotated[float, Field(gt=0, le=1e8, allow_inf_nan=False)] = Field(
        description="Células vezes dias do período: o denominador dos alertas falsos por célula e dia"
    )
    events: Count = Field(description="Eventos do gabarito, menos outage, que começam no período")
    events_detected: Count = Field(description="Desses, os cruzados por algum alerta")
    alerts: Count = Field(description="Alertas do detector (sem a regra de outage) que começam no período")
    false_alerts: Count = Field(description="Alertas que não cruzam nenhum evento")
    outage_only_alerts: Count = Field(description="Alertas que só cruzam outage: nem certos nem falsos")
    median_delay_minutes: Annotated[float, Field(ge=0, allow_inf_nan=False)] | None

    @model_validator(mode="after")
    def check(self) -> Self:
        if self.period_end <= self.period_start:
            raise ValueError("period_end deve ser posterior a period_start")
        if self.events_detected > self.events:
            raise ValueError("events_detected maior que events")
        if self.false_alerts + self.outage_only_alerts > self.alerts:
            raise ValueError("false_alerts mais outage_only_alerts maior que alerts")
        return self


class EvaluationsReplace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analysis_run_id: uuid.UUID
    evaluations: list[EvaluationCreate] = Field(min_length=1, max_length=2)

    @model_validator(mode="after")
    def check_scopes(self) -> Self:
        if len({item.scope for item in self.evaluations}) != len(self.evaluations):
            raise ValueError("escopo repetido")
        return self


class Rates(BaseModel):
    """Por alerta e por evento, e nao por medição: não comparáveis ao F1 por medição da Etapa 3."""

    precision: float | None = Field(description="Alertas certos sobre alertas, sem os que só cruzam outage")
    recall: float | None = Field(description="Eventos detectados sobre eventos")
    f1: float | None
    false_alerts_per_cell_day: float


class EvaluationRead(Rates):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    model_version_id: uuid.UUID
    analysis_run_id: uuid.UUID
    simulation_run_id: uuid.UUID
    scope: EvaluationScope
    period_start: datetime
    period_end: datetime
    cells: int
    cell_days: float
    events: int
    events_detected: int
    alerts: int
    false_alerts: int
    outage_only_alerts: int
    median_delay_minutes: float | None
    created_at: datetime


class InferenceStatCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID = Field(description="Gerado pelo detector; reenviar a mesma janela não duplica")
    model_version: ModelVersionCreate
    window_start: UtcDatetime
    window_end: UtcDatetime
    inferences: Annotated[int, Field(ge=1, le=100_000_000)]
    measurements: Count
    total_seconds: Seconds
    max_seconds: Seconds
    p95_seconds: Seconds

    @model_validator(mode="after")
    def check(self) -> Self:
        if self.window_end <= self.window_start:
            raise ValueError("window_end deve ser posterior a window_start")
        if not self.p95_seconds <= self.max_seconds <= self.total_seconds + 1e-9:
            raise ValueError("esperado p95_seconds <= max_seconds <= total_seconds")
        return self


class ScopeSummary(Rates):
    analyses: int
    period_start: datetime
    period_end: datetime
    cell_days: float
    events: int
    events_detected: int
    alerts: int
    false_alerts: int
    outage_only_alerts: int


class LatencySummary(BaseModel):
    windows: int
    inferences: int
    measurements: int
    mean_seconds: float = Field(description="Por passo de avaliação")
    mean_ms_per_measurement: float | None
    max_seconds: float
    worst_p95_seconds: float = Field(description="O maior p95 entre as janelas")
    last_window_end: datetime


class DriftSummary(BaseModel):
    analysis_run_id: uuid.UUID = Field(description="A análise mais recente com relatório de drift")
    current_start: datetime
    current_end: datetime
    alerts: int
    variables_with_alert: list[str]


class ModelPerformance(BaseModel):
    model_version_id: uuid.UUID
    scopes: dict[EvaluationScope, ScopeSummary] = Field(description="Só os escopos com avaliação")
    latency: LatencySummary | None
    drift: DriftSummary | None


class DriftReportCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: DriftKind
    variable: Annotated[str, Field(min_length=1, max_length=50, pattern=r"^[a-z_]+$")]
    metric: DriftMetric
    reference_start: UtcDatetime
    reference_end: UtcDatetime
    current_start: UtcDatetime
    current_end: UtcDatetime
    value: Annotated[float, Field(ge=0, le=1e6, allow_inf_nan=False)]
    p_value: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)] | None
    threshold: Annotated[float, Field(gt=0, le=1e6, allow_inf_nan=False)]
    alert: bool
    reference_count: Annotated[int, Field(ge=1, le=100_000_000)]
    current_count: Annotated[int, Field(ge=1, le=100_000_000)]

    @model_validator(mode="after")
    def check(self) -> Self:
        if self.current_end <= self.current_start or self.reference_end <= self.reference_start:
            raise ValueError("cada período precisa terminar depois de começar")
        if self.alert != (self.value >= self.threshold):
            raise ValueError("alert deve ser value >= threshold")
        return self


class DriftReportsReplace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analysis_run_id: uuid.UUID
    reports: list[DriftReportCreate] = Field(min_length=1, max_length=MAX_REPORTS)

    @model_validator(mode="after")
    def check_unique(self) -> Self:
        keys = [(item.kind, item.variable, item.metric) for item in self.reports]
        if len(set(keys)) != len(keys):
            raise ValueError("variável e métrica repetidas")
        return self


class DriftReportRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    model_version_id: uuid.UUID
    analysis_run_id: uuid.UUID
    simulation_run_id: uuid.UUID
    kind: DriftKind
    variable: str
    metric: DriftMetric
    reference_start: datetime
    reference_end: datetime
    current_start: datetime
    current_end: datetime
    value: float
    p_value: float | None
    threshold: float
    alert: bool
    reference_count: int
    current_count: int
    created_at: datetime

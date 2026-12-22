import uuid
from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from app.modules.analyses import risk_policy
from app.modules.analyses.models import (
    AnalysisMode,
    AnalysisStatus,
    Classification,
    ExplanationMethod,
    Severity,
    Stage,
)
from app.modules.cells.schemas import CellCode
from app.modules.simulations.schemas import UtcDatetime, _check_storable

MAX_ANOMALIES = 10_000
OUTAGE = "outage"
Unit = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Storable = Annotated[dict[str, Any], AfterValidator(_check_storable)]
StorableList = Annotated[list[dict[str, Any]], AfterValidator(_check_storable)]


class Components(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deviation: Unit
    affected_indicators: Unit
    persistence: Unit
    user_impact: Unit
    spread: Unit | None = Field(description="Nulo quando a célula é a única da região")


class AssessmentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stage: Stage
    assessed_at: UtcDatetime
    classification: Classification
    confidence: Unit | None = Field(description="Nulo quando a classe veio de uma regra")
    score: float = Field(ge=0, le=100, allow_inf_nan=False)
    severity: Severity
    components: Components


class ExplanationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    method: ExplanationMethod
    stage: Stage
    factors: StorableList
    summary: Annotated[str, Field(min_length=1, max_length=2000), AfterValidator(_check_storable)]


class AnomalyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    cell_code: CellCode
    rule: Annotated[str, Field(min_length=1, max_length=30), AfterValidator(_check_storable)]
    started_at: UtcDatetime
    confirmed_at: UtcDatetime
    ended_at: UtcDatetime = Field(description="Fim da última medição detectada, exclusivo")
    max_score: float | None = Field(allow_inf_nan=False, description="Nulo na regra de outage")
    assessments: list[AssessmentCreate] = Field(min_length=1, max_length=2)
    explanations: list[ExplanationCreate] = Field(max_length=8)

    @model_validator(mode="after")
    def check_consistency(self) -> Self:
        if not self.started_at <= self.confirmed_at < self.ended_at:
            raise ValueError("é preciso started_at <= confirmed_at < ended_at")
        if (self.rule == OUTAGE) != (self.max_score is None):
            raise ValueError("max_score é nulo somente na regra de outage")
        stages = [item.stage for item in self.assessments]
        if stages[0] != Stage.CONFIRMATION or len(set(stages)) != len(stages):
            raise ValueError("as avaliações são confirmation e, se houver, final, nessa ordem")
        if self.assessments[0].assessed_at != self.confirmed_at:
            raise ValueError("a avaliação de confirmation acontece em confirmed_at")
        if len(self.assessments) == 2 and self.assessments[1].assessed_at <= self.confirmed_at:
            raise ValueError("a avaliação final é posterior à confirmação")
        for item in self.assessments:
            if (item.classification == Classification.OUTAGE) != (self.rule == OUTAGE):
                raise ValueError("a classe outage vem somente da regra de outage")
        return self


class ModelVersionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(min_length=1, max_length=100), AfterValidator(_check_storable)]
    version: Annotated[str, Field(min_length=1, max_length=50), AfterValidator(_check_storable)]
    artifact_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    details: Storable


class AnalysisCreate(BaseModel):
    """O analysis.json gerado por `network_analytics analyze`."""

    model_config = ConfigDict(extra="forbid")

    format: int = Field(ge=1, le=1)
    id: uuid.UUID = Field(description="Gerado na origem; reenviar o mesmo conteúdo não duplica")
    model_version: ModelVersionCreate
    simulation_run_id: uuid.UUID
    risk_policy_version: str = Field(max_length=20)
    new_network: bool
    started_at: UtcDatetime = Field(description="Início do período analisado")
    ended_at: UtcDatetime = Field(description="Fim do período analisado, exclusivo")
    anomalies: list[AnomalyCreate] = Field(max_length=MAX_ANOMALIES)

    @model_validator(mode="after")
    def check_consistency(self) -> Self:
        if self.ended_at <= self.started_at:
            raise ValueError("ended_at deve ser posterior a started_at")
        if self.risk_policy_version not in risk_policy.POLICIES:
            raise ValueError(f"versão de política de risco desconhecida: {self.risk_policy_version}")
        if len({anomaly.id for anomaly in self.anomalies}) != len(self.anomalies):
            raise ValueError("há anomalias com id repetido")
        for anomaly in self.anomalies:
            if anomaly.started_at < self.started_at or anomaly.confirmed_at >= self.ended_at:
                raise ValueError(f"anomalia {anomaly.id} fora do período analisado")
            for item in anomaly.assessments:
                self._check_risk(anomaly, item)
        return self

    def _check_risk(self, anomaly: AnomalyCreate, item: AssessmentCreate) -> None:
        """O score corresponde aos componentes, e a severidade ao score, pela mesma politica."""
        version = self.risk_policy_version
        components = item.components.model_dump()
        expected = risk_policy.risk_score(version, components, outage=anomaly.rule == OUTAGE)
        if abs(expected - item.score) > risk_policy.TOLERANCE:
            raise ValueError(
                f"anomalia {anomaly.id}, {item.stage}: score {item.score} não corresponde aos componentes "
                f"({expected:.2f} pela política {version})"
            )
        if risk_policy.severity(version, item.score) != item.severity:
            raise ValueError(
                f"anomalia {anomaly.id}, {item.stage}: severidade {item.severity} não corresponde ao score"
            )


class AnalysisResult(BaseModel):
    """Mensagem de analysis-results: um passo da analise continua, validado como o POST /analyses.

    anomaly: uma anomalia, com as avaliacoes feitas ate agora. completed: a transmissao acabou.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["anomaly", "completed"]
    analysis: AnalysisCreate

    @model_validator(mode="after")
    def check_size(self) -> Self:
        if len(self.analysis.anomalies) != (self.type == "anomaly"):
            raise ValueError("anomaly leva exatamente uma anomalia, e completed, nenhuma")
        return self


class ModelVersionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    version: str
    artifact_sha256: str
    details: dict[str, Any]


class AnalysisRead(BaseModel):
    id: uuid.UUID
    model_version: ModelVersionRead
    simulation_run_id: uuid.UUID
    risk_policy_version: str
    mode: AnalysisMode
    status: AnalysisStatus = Field(description="running enquanto a análise contínua recebe dados")
    started_at: datetime = Field(description="Início do período analisado")
    ended_at: datetime
    created_at: datetime
    anomalies: int
    by_classification: dict[str, int] = Field(description="Pela avaliação mais recente de cada anomalia")
    by_severity: dict[str, int]
    incidents: int


class AssessmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    stage: Stage
    assessed_at: datetime
    classification: Classification
    confidence: float | None
    score: float
    severity: Severity
    deviation: float
    affected_indicators: float
    persistence: float
    user_impact: float
    spread: float | None
    points: dict[str, float] = Field(description="Pontos de cada componente no score")


class ExplanationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    method: ExplanationMethod
    stage: Stage
    factors: list[dict[str, Any]]
    summary: str


class AnomalyRead(BaseModel):
    id: uuid.UUID
    analysis_run_id: uuid.UUID
    cell_id: uuid.UUID
    cell_code: str
    rule: str
    started_at: datetime
    confirmed_at: datetime
    ended_at: datetime
    max_score: float | None
    classification: Classification = Field(description="Da avaliação mais recente")
    score: float
    severity: Severity
    incident_id: uuid.UUID | None


class AnomalyDetail(AnomalyRead):
    assessments: list[AssessmentRead]
    explanations: list[ExplanationRead]

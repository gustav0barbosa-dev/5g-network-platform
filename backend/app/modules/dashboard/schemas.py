import uuid

from pydantic import BaseModel, Field

from app.modules.analyses.models import Severity
from app.modules.analyses.schemas import AnomalyRead
from app.modules.cells.schemas import CellStats
from app.modules.regions.schemas import RegionRead


class RegionOverview(BaseModel):
    region: RegionRead
    cells: int
    active_incidents: int = Field(description="OPEN ou ACKNOWLEDGED")
    average_risk: float | None = Field(description="Média do score dos incidentes ativos; nulo sem nenhum")
    max_risk: float | None


class Overview(BaseModel):
    analysis_run_id: uuid.UUID | None
    cells: CellStats
    active_incidents: int
    active_by_severity: dict[Severity, int]
    incidents_by_status: dict[str, int]
    average_risk: float | None = Field(description="Média do score dos incidentes ativos; nulo sem nenhum")
    regions: list[RegionOverview]


class ScoreBin(BaseModel):
    lower: int
    upper: int
    anomalies: int


class Composition(BaseModel):
    severity: Severity
    anomalies: int
    points: dict[str, float] = Field(description="Pontos médios de cada componente no score")


class RiskiestAnomaly(AnomalyRead):
    points: dict[str, float]


class RiskSummary(BaseModel):
    """Pela avaliacao mais recente de cada anomalia."""

    analysis_run_id: uuid.UUID
    risk_policy_version: str
    weights: dict[str, float]
    anomalies: int
    average_score: float | None
    by_severity: dict[Severity, int]
    histogram: list[ScoreBin]
    composition: list[Composition]
    top: list[RiskiestAnomaly]

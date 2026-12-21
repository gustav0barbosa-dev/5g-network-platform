"""Registro unico dos modelos: o Alembic so enxerga tabelas importadas aqui."""

from app.infrastructure.database.base import Base
from app.modules.analyses.models import AnalysisRun, Anomaly, Explanation, ModelVersion, RiskAssessment
from app.modules.cells.models import Cell
from app.modules.incidents.models import Incident, IncidentAnomaly, IncidentEvent
from app.modules.ingestions.models import IngestionBatch, IngestionRejection
from app.modules.metrics.models import NetworkMetric
from app.modules.regions.models import Region
from app.modules.simulations.models import SimulationEvent, SimulationRun
from app.modules.users.models import User

__all__ = [
    "AnalysisRun",
    "Anomaly",
    "Base",
    "Cell",
    "Explanation",
    "Incident",
    "IncidentAnomaly",
    "IncidentEvent",
    "IngestionBatch",
    "IngestionRejection",
    "ModelVersion",
    "NetworkMetric",
    "Region",
    "RiskAssessment",
    "SimulationEvent",
    "SimulationRun",
    "User",
]

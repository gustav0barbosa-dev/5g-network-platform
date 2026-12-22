"""Registro unico dos modelos: o Alembic so enxerga tabelas importadas aqui."""

from app.infrastructure.database.base import Base
from app.modules.analyses.models import AnalysisRun, Anomaly, Explanation, ModelVersion, RiskAssessment
from app.modules.cells.models import Cell
from app.modules.incidents.models import Incident, IncidentAnomaly, IncidentEvent
from app.modules.ingestions.models import IngestionBatch, IngestionRejection
from app.modules.live.models import SimulationSession
from app.modules.metrics.models import NetworkMetric
from app.modules.model_monitoring.models import DataDriftReport, ModelEvaluation, ModelInferenceStat
from app.modules.references.models import SeasonalReference
from app.modules.regions.models import Region
from app.modules.simulations.models import SimulationEvent, SimulationRun
from app.modules.users.models import User
from app.modules.workers.models import WorkerHeartbeat

__all__ = [
    "AnalysisRun",
    "DataDriftReport",
    "Anomaly",
    "Base",
    "Cell",
    "Explanation",
    "Incident",
    "IncidentAnomaly",
    "IncidentEvent",
    "IngestionBatch",
    "IngestionRejection",
    "ModelEvaluation",
    "ModelInferenceStat",
    "ModelVersion",
    "NetworkMetric",
    "Region",
    "RiskAssessment",
    "SeasonalReference",
    "SimulationEvent",
    "SimulationRun",
    "SimulationSession",
    "User",
    "WorkerHeartbeat",
]

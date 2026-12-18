"""Registro unico dos modelos: o Alembic so enxerga tabelas importadas aqui."""

from app.infrastructure.database.base import Base
from app.modules.cells.models import Cell
from app.modules.ingestions.models import IngestionBatch, IngestionRejection
from app.modules.metrics.models import NetworkMetric
from app.modules.regions.models import Region
from app.modules.simulations.models import SimulationEvent, SimulationRun

__all__ = [
    "Base",
    "Cell",
    "IngestionBatch",
    "IngestionRejection",
    "NetworkMetric",
    "Region",
    "SimulationEvent",
    "SimulationRun",
]

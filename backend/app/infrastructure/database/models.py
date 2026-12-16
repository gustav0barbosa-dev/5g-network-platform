"""Registro unico dos modelos: o Alembic so enxerga tabelas importadas aqui."""

from app.infrastructure.database.base import Base
from app.modules.cells.models import Cell
from app.modules.regions.models import Region

__all__ = ["Base", "Cell", "Region"]

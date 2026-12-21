import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.modules.analyses.service import ensure_model_version
from app.modules.cells.service import find_cell_ids
from app.modules.references.models import SeasonalReference
from app.modules.references.schemas import SeasonalReferenceCreate

# Largura da faixa esperada: mediana mais ou menos 2 escalas (MAD convertida em desvio padrao).
BAND = 2.0


def save_reference(session: Session, data: SeasonalReferenceCreate) -> int:
    """Pode ser repetido: a referencia de um artefato e sempre a mesma."""
    cells = {item.cell_code: item for item in data.cells}
    ids = find_cell_ids(session, cells)
    if missing := sorted(cells.keys() - ids.keys()):
        raise NotFoundError(f"Células não encontradas: {', '.join(missing)}")
    try:
        model_id = ensure_model_version(session, data)
        rows = [
            {
                "id": uuid.uuid4(),
                "model_version_id": model_id,
                "cell_id": ids[code],
                "timezone": data.timezone,
                "median": cells[code].median,
                "scale": cells[code].scale,
            }
            for code in sorted(cells)  # ordem fixa: dois envios juntos nao entram em deadlock
        ]
        statement = pg_insert(SeasonalReference.__table__).values(rows)
        session.execute(
            statement.on_conflict_do_update(
                index_elements=["model_version_id", "cell_id"],
                set_={name: statement.excluded[name] for name in ("timezone", "median", "scale")}
                | {"updated_at": func.now()},
            )
        )
        session.commit()
    except Exception:
        session.rollback()
        raise
    return len(rows)


class ExpectedBand:
    """Faixa esperada de uma celula em um instante, pela hora local dele."""

    def __init__(self, reference: SeasonalReference) -> None:
        self._zone = ZoneInfo(reference.timezone)
        self._median, self._scale = reference.median, reference.scale

    def at(self, instant: datetime) -> dict[str, dict[str, float]]:
        local = instant.astimezone(self._zone)
        group = local.hour + 24 * (local.weekday() >= 5)
        found = {}
        for name, medians in self._median.items():
            median, scale = medians[group], self._scale.get(name, [None] * 48)[group]
            if median is not None and scale is not None:
                found[name] = {
                    "low": round(median - BAND * scale, 3),
                    "median": round(median, 3),
                    "high": round(median + BAND * scale, 3),
                }
        return found


def find_band(
    session: Session, cell_id: uuid.UUID, model_version_id: uuid.UUID | None
) -> ExpectedBand | None:
    """Sem modelo, a publicada por ultimo: uma simulacao ao vivo so tem analise depois do primeiro alerta."""
    query = select(SeasonalReference).where(SeasonalReference.cell_id == cell_id)
    if model_version_id is not None:
        query = query.where(SeasonalReference.model_version_id == model_version_id)
    reference = session.scalar(query.order_by(SeasonalReference.updated_at.desc()).limit(1))
    return ExpectedBand(reference) if reference else None

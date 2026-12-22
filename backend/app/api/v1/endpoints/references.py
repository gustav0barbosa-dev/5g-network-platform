from fastapi import APIRouter

from app.infrastructure.database.session import SessionDep
from app.modules.references import service
from app.modules.references.schemas import SeasonalReferenceCreate, SeasonalReferenceSaved

router = APIRouter(prefix="/seasonal-references", tags=["Análises"])


@router.put(
    "",
    response_model=SeasonalReferenceSaved,
    summary="Publicar a referência sazonal de um artefato, de onde sai a faixa esperada",
)
def save_reference(data: SeasonalReferenceCreate, session: SessionDep):
    return SeasonalReferenceSaved(cells=service.save_reference(session, data))

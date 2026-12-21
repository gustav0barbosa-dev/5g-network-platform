import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.infrastructure.database.session import SessionDep
from app.modules.simulations import service
from app.modules.simulations.schemas import (
    SimulationCreate,
    SimulationEventRead,
    SimulationEventsAppend,
    SimulationRead,
)

router = APIRouter(prefix="/simulations", tags=["Simulações"])

Limit = Annotated[int, Query(ge=1, le=500)]
Offset = Annotated[int, Query(ge=0, le=1_000_000)]


@router.post(
    "",
    response_model=SimulationRead,
    status_code=status.HTTP_201_CREATED,
    responses={200: {"model": SimulationRead, "description": "Já registrada, com o mesmo conteúdo"}},
    summary="Registrar simulação e gabarito dos eventos injetados",
)
def register_simulation(data: SimulationCreate, session: SessionDep, response: Response):
    """`started_at` e `finished_at` são o período simulado, e não a hora em que o simulador rodou."""
    run, created = service.register_simulation(session, data)
    if not created:
        response.status_code = status.HTTP_200_OK
    return run


@router.get("", response_model=list[SimulationRead], summary="Listar simulações, mais recentes primeiro")
def list_simulations(session: SessionDep, limit: Limit = 100, offset: Offset = 0):
    return service.list_simulations(session, limit=limit, offset=offset)


@router.get("/{simulation_id}", response_model=SimulationRead, summary="Buscar simulação")
def get_simulation(simulation_id: uuid.UUID, session: SessionDep):
    return service.get_simulation(session, simulation_id)


@router.get(
    "/{simulation_id}/events",
    response_model=list[SimulationEventRead],
    summary="Listar eventos injetados, em ordem de início",
)
def list_events(simulation_id: uuid.UUID, session: SessionDep, limit: Limit = 100, offset: Offset = 0):
    return service.list_events(session, simulation_id, limit=limit, offset=offset)


@router.post(
    "/{simulation_id}/events",
    summary="Acrescentar ao gabarito eventos injetados com a simulação em andamento",
)
def append_events(
    simulation_id: uuid.UUID, data: SimulationEventsAppend, session: SessionDep
) -> dict[str, int]:
    """Pode ser repetido. Depois disso, reenviar a simulação original pelo POST é conflito."""
    return {"created": service.append_events(session, simulation_id, data.events)}

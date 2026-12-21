from fastapi import APIRouter, Depends

from app.api.security import authorize
from app.api.v1.endpoints import (
    analyses,
    anomalies,
    auth,
    cells,
    dashboard,
    incidents,
    ingestions,
    live,
    metrics,
    references,
    regions,
    simulations,
)

protected = APIRouter(dependencies=[Depends(authorize)])
protected.include_router(regions.router)
protected.include_router(cells.router)
protected.include_router(ingestions.router)
protected.include_router(metrics.router)
protected.include_router(simulations.router)
protected.include_router(analyses.router)
protected.include_router(anomalies.router)
protected.include_router(incidents.router)
protected.include_router(dashboard.router)
protected.include_router(references.router)
protected.include_router(live.router)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth.router)
api_router.include_router(protected)

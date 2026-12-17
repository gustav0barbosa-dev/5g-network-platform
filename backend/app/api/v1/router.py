from fastapi import APIRouter

from app.api.v1.endpoints import (
    analyses,
    anomalies,
    cells,
    incidents,
    ingestions,
    metrics,
    regions,
    simulations,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(regions.router)
api_router.include_router(cells.router)
api_router.include_router(ingestions.router)
api_router.include_router(metrics.router)
api_router.include_router(simulations.router)
api_router.include_router(analyses.router)
api_router.include_router(anomalies.router)
api_router.include_router(incidents.router)

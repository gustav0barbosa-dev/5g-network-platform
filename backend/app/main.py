from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings

app = FastAPI(
    title="5G Analytics Service",
    description="Detecção de anomalias e previsão de demanda com ML para a plataforma 5G",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health_check():
    return {"status": "UP", "service": "analytics-service"}


# Routers de domínio serão registrados aqui conforme forem implementados, e.g.:
# from app.api import anomalies, predictions
# app.include_router(anomalies.router, prefix="/api/v1/anomalies", tags=["anomalies"])
# app.include_router(predictions.router, prefix="/api/v1/predictions", tags=["predictions"])

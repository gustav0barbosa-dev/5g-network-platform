from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import health, prometheus
from app.api.v1.router import api_router
from app.core.config import settings
from app.core.errors import register_error_handlers
from app.core.logging import configure_logging
from app.core.observability import RequestContextMiddleware

configure_logging(settings.LOG_LEVEL, settings.LOG_FORMAT)

app = FastAPI(
    title="Network Intelligence API",
    description="5G Network Monitoring, Anomaly Detection & Risk Intelligence",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)
# Por ultimo: fica por fora do CORS e ve todas as respostas.
app.add_middleware(RequestContextMiddleware)

register_error_handlers(app)
app.include_router(health.router)
app.include_router(prometheus.router)
app.include_router(api_router)

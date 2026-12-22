from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    APP_NAME: str = "network-intelligence-backend"
    ENVIRONMENT: str = "local"
    LOG_LEVEL: str = "INFO"
    LOG_FORMAT: Literal["text", "json"] = "text"

    DATABASE_URL: str = (
        "postgresql+psycopg://network_intelligence:network_intelligence@localhost:5432/network_intelligence"
    )
    CORS_ORIGINS: list[str] = ["http://localhost:5173"]

    JWT_SECRET: str = Field(default="", description="Vazio: aleatorio a cada inicio")
    JWT_EXPIRES_MINUTES: int = Field(default=480, gt=0)
    BOOTSTRAP_USERS: str = Field(default="", description="usuario:papel:senha, separados por virgula")

    INGESTION_MAX_FILE_MB: int = Field(default=20, gt=0)
    INGESTION_MAX_ROWS: int = Field(default=100_000, gt=0)

    KAFKA_BOOTSTRAP_SERVERS: str = "127.0.0.1:29092"
    KAFKA_METRICS_TOPIC: str = "network-metrics"
    KAFKA_METRICS_DLQ_TOPIC: str = "network-metrics-dlq"
    KAFKA_ANALYSIS_TOPIC: str = "analysis-results"
    KAFKA_ANALYSIS_DLQ_TOPIC: str = "analysis-results-dlq"
    KAFKA_COMMANDS_TOPIC: str = "simulation-commands"
    KAFKA_GROUP_PREFIX: str = "network-intelligence"
    KAFKA_BATCH_SIZE: int = Field(default=1000, gt=0)

    # Porta do /metrics dos consumidores; 0 desliga. A API serve o seu em /metrics.
    WORKER_METRICS_PORT: int = Field(default=0, ge=0, le=65535)
    # Sem heartbeat ha mais que isso, o worker conta como parado em /health/ready.
    WORKER_STALE_SECONDS: int = Field(default=90, gt=0)


settings = Settings()

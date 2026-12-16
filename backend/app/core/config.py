from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    APP_NAME: str = "network-intelligence-backend"
    ENVIRONMENT: str = "local"
    LOG_LEVEL: str = "INFO"

    DATABASE_URL: str = (
        "postgresql+psycopg://network_intelligence:network_intelligence@localhost:5432/network_intelligence"
    )
    CORS_ORIGINS: list[str] = ["http://localhost:5173"]


settings = Settings()

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    APP_NAME: str = "analytics-service"
    ENVIRONMENT: str = "local"

    DATABASE_URL: str = "postgresql://platform5g:platform5g@localhost:5432/platform5g"
    KAFKA_BOOTSTRAP_SERVERS: str = "localhost:9092"

    CORS_ORIGINS: list[str] = ["http://localhost:5173"]

    class Config:
        env_file = ".env"


settings = Settings()

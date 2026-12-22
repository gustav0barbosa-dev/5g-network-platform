from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

NAME_PATTERN = r"^[a-z][a-z0-9-]*$"


class HeartbeatCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    started_at: datetime = Field(description="Quando o processo começou: muda se ele reiniciar")
    details: dict[str, Any] = Field(default_factory=dict, description="Contagens do processo, livres")


class WorkerRead(BaseModel):
    name: str
    started_at: datetime
    beat_at: datetime = Field(description="Último sinal, na hora do banco")
    age_seconds: float
    alive: bool = Field(description="Sinal mais recente que WORKER_STALE_SECONDS")
    details: dict[str, Any]

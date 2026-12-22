import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator

from app.modules.analyses import risk_policy
from app.modules.analyses.models import ModelEventType, ModelStatus
from app.modules.analyses.schemas import ModelVersionCreate, Storable
from app.modules.simulations.schemas import _check_storable

Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
REGISTRATION = {"training_dataset_sha256", "training_simulation_run_id", "validation", "risk_policy_version"}
Note = Annotated[str, Field(min_length=1, max_length=2000), AfterValidator(_check_storable)]


class ModelVersionRegister(ModelVersionCreate):
    """O que `network_analytics register` envia: a identidade do artefato e de onde ele veio."""

    training_dataset_sha256: Sha256 = Field(
        description="SHA-256 da lista ordenada 'hash  arquivo' do dataset de treino, como a do sha256sum"
    )
    training_simulation_run_id: uuid.UUID = Field(description="A simulação que gerou o dataset de treino")
    validation: Storable = Field(description="Métricas do detector e do classificador na validação")
    risk_policy_version: str = Field(max_length=20)

    @field_validator("risk_policy_version")
    @classmethod
    def known_policy(cls, value: str) -> str:
        if value not in risk_policy.POLICIES:
            raise ValueError(f"versão de política de risco desconhecida: {value}")
        return value

    def identity(self) -> ModelVersionCreate:
        fields = set(ModelVersionCreate.model_fields)
        return ModelVersionCreate.model_validate(self.model_dump(include=fields))

    def registration(self) -> dict[str, Any]:
        return self.model_dump(include=REGISTRATION)


class ModelStatusChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: Note | None = None


class ModelVersionSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    version: str
    artifact_sha256: str
    details: dict[str, Any]
    status: ModelStatus
    training_dataset_sha256: str | None = Field(description="Nulo enquanto a versão não foi registrada")
    training_simulation_run_id: uuid.UUID | None
    validation: dict[str, Any] | None
    risk_policy_version: str | None
    registered_at: datetime | None
    created_at: datetime


class ModelVersionEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    sequence: int
    event_type: ModelEventType
    from_status: ModelStatus | None
    to_status: ModelStatus
    occurred_at: datetime
    username: str
    note: str | None
    details: dict[str, Any]


class ModelVersionDetail(ModelVersionSummary):
    events: list[ModelVersionEventRead]


class ModelHistoryEntry(ModelVersionEventRead):
    model_version_id: uuid.UUID
    version: str
    artifact_sha256: str

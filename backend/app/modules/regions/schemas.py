import uuid
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints


class RegionCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=100)]
    state: Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]


class RegionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    state: str

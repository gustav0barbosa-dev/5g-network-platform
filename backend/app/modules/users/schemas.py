from pydantic import BaseModel, ConfigDict, Field

from app.modules.users.models import Role


class TokenRead(BaseModel):
    access_token: str
    token_type: str = Field(description="Sempre bearer")
    expires_in: int = Field(description="Segundos")


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    username: str
    role: Role

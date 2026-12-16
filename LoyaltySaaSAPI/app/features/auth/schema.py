from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.features.admins.schema import AdminResponse, Password, Username


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    username: Username
    password: Annotated[SecretStr, Field(min_length=1)]


class AccessTokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"


class RefreshResponse(AccessTokenResponse):
    admin: AdminResponse


class VerifyPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    current_password: Annotated[SecretStr, Field(min_length=1, max_length=72)]


class PasswordVerification(BaseModel):
    verification_token: str


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    verification_token: Annotated[SecretStr, Field(min_length=1, max_length=2048)]
    new_password: Password

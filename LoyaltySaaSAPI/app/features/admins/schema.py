from datetime import datetime
from typing import Annotated

from pydantic import (
    AfterValidator, BaseModel, ConfigDict, EmailStr, Field, SecretStr,
    StringConstraints, field_validator,
)

Username = Annotated[
    str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=100)
]


def _validate_password(password: SecretStr) -> SecretStr:
    if len(password.get_secret_value().encode("utf-8")) > 72:
        raise ValueError("Password must not exceed 72 UTF-8 bytes.")
    return password


Password = Annotated[SecretStr, Field(min_length=8), AfterValidator(_validate_password)]


class _AdminInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    username: Username
    email: Annotated[EmailStr, Field(max_length=255)]

    @field_validator("email", mode="before")
    @classmethod
    def trim_email(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class AdminCreate(_AdminInput):
    password: Password


class AdminUpdate(_AdminInput):
    password: Password | None = None

    @field_validator("password")
    @classmethod
    def reject_null_password(cls, value: SecretStr | None) -> SecretStr:
        if value is None:
            raise ValueError("Omit the password to keep the current password.")
        return value


class AdminResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str
    created_at: datetime
    updated_at: datetime


class AdminFilters(BaseModel):
    search: str | None = None
    page: Annotated[int, Field(gt=0)] = 1
    page_size: Annotated[int, Field(gt=0, le=100)] = 20

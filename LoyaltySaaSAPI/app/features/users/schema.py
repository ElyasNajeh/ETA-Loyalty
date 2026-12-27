from datetime import datetime
from typing import Annotated, Literal, Self
from unicodedata import category, normalize
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    StringConstraints,
    model_validator,
)

from app.features.authorization.registry import RoleName
from app.shared.pagination import ListFilters

MAX_PASSWORD_LENGTH = 1024
CurrentPassword = Annotated[
    SecretStr, Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)
]
Password = Annotated[SecretStr, Field(min_length=8, max_length=MAX_PASSWORD_LENGTH)]


def normalize_username(value: str) -> str:
    normalized = normalize("NFC", normalize("NFC", value.strip()).casefold())
    if (
        not 1 <= len(normalized) <= 100
        or any(
            character not in "._-" and category(character)[0] not in {"L", "M", "N"}
            for character in normalized
        )
        or not any(character.isalnum() for character in normalized)
    ):
        raise ValueError(
            "Use letters, numbers, dots, underscores or hyphens for the username."
        )
    return normalized


def normalize_full_name(value: str) -> str:
    normalized = normalize("NFC", value)
    if len(normalized) > 200 or any(
        category(character) == "Cc" for character in normalized
    ):
        raise ValueError("Full name is too long or contains a control character.")
    return normalized


def normalize_email(value: str) -> str:
    return normalize("NFC", value.lower())


Username = Annotated[
    str,
    StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=100),
    AfterValidator(normalize_username),
]
FullName = Annotated[
    str,
    StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(normalize_full_name),
]
Email = Annotated[EmailStr, AfterValidator(normalize_email), Field(max_length=255)]


class UserInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    username: Username
    full_name: FullName
    email: Email


class PasswordReplacement(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    new_password: Password
    password_confirmation: Password

    @model_validator(mode="after")
    def passwords_match(self) -> Self:
        if self.new_password != self.password_confirmation:
            raise ValueError("Password confirmation must match the new password.")
        return self


class MerchantOwnerCreate(UserInput):
    password: Password


class UserProfilePatch(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    username: Username | None = None
    full_name: FullName | None = None
    email: Email | None = None

    @model_validator(mode="after")
    def validate_update(self) -> Self:
        if not self.model_fields_set or any(
            getattr(self, field) is None for field in self.model_fields_set
        ):
            raise ValueError(
                "Provide at least one profile field. Profile fields cannot be null."
            )
        return self


class UserStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_active: Annotated[bool, Field(strict=True)]


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    full_name: str
    username: str
    email: str
    role: RoleName
    merchant_id: UUID | None
    branch_id: UUID | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class IdentityResponse(UserResponse):
    permissions: list[str] = Field(default_factory=list)


class UserFilters(ListFilters):
    sort_by: Literal["id", "username", "email", "full_name", "created_at"] = "id"

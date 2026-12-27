from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.features.users.schema import (
    CurrentPassword,
    Email,
    PasswordReplacement,
    UserInput,
)
from app.shared.fields import StrictInput


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    # Keep invalid username shapes on the same generic authentication path.
    username: Annotated[str, StringConstraints(strict=True, max_length=100)]
    password: CurrentPassword


class ChangePasswordRequest(PasswordReplacement):
    current_password: CurrentPassword


class UpdateOwnProfile(UserInput):
    current_password: CurrentPassword
    email_verification_id: UUID | None = None


class StartEmailChange(StrictInput):
    email: Email
    language: Literal["ar", "en"] = "ar"


class EmailChangeReference(StrictInput):
    challenge_id: UUID


class VerifyEmailChange(EmailChangeReference):
    email: Email
    code: Annotated[
        str,
        StringConstraints(
            strict=True, min_length=6, max_length=6, pattern=r"^[0-9]{6}$"
        ),
    ]


class EmailChangeSent(BaseModel):
    challenge_id: UUID
    expires_at: datetime
    resend_at: datetime
    delivery: Literal["accepted", "uncertain"]


class EmailChangeVerified(BaseModel):
    expires_at: datetime

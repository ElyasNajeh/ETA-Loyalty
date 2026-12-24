import re
from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AfterValidator, ConfigDict, SecretStr, StringConstraints, field_validator, model_validator

from app.features.customers.phone import normalize_phone
from app.features.loyalty.schema import CustomerLoyaltyDetails
from app.shared.fields import Name, StrictBool, StrictInput
from app.shared.pagination import ListFilters

CustomerPhone = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=48), AfterValidator(normalize_phone)]
RegistrationCode = Annotated[str, StringConstraints(min_length=32, max_length=32, pattern=r"^[a-f0-9]{32}$")]


class EnrollmentInput(StrictInput):
    full_name: Name
    phone: CustomerPhone


class ManualRegistration(EnrollmentInput):
    registration_branch_id: UUID | None = None


class CustomerPatch(StrictInput):
    full_name: Name | None = None
    phone: CustomerPhone | None = None

    @model_validator(mode="after")
    def required_changes(self) -> Self:
        if not self.model_fields_set or any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("Provide a name or phone number to change.")
        return self


class CustomerResponse(EnrollmentInput):
    model_config = ConfigDict(from_attributes=True)

    # Stored canonical numbers are already normalized; keep historical records readable
    # if numbering metadata changes in a future dependency release.
    phone: str
    id: UUID
    merchant_id: UUID
    registration_branch_id: UUID
    is_active: bool
    created_at: datetime
    updated_at: datetime


class CustomerDetail(CustomerResponse):
    loyalty: CustomerLoyaltyDetails | None = None
    loyalty_code: str | None = None


class CustomerFilters(ListFilters):
    registration_branch_id: UUID | None = None
    sort_by: Literal["full_name", "phone", "created_at"] = "created_at"


class CustomerCount(StrictInput):
    merchant_id: UUID
    registration_branch_id: UUID | None
    total: int


class EnrollmentPage(StrictInput):
    merchant_name: str
    merchant_name_ar: str | None
    merchant_name_en: str | None
    branch_name: str
    branch_name_ar: str | None
    branch_name_en: str | None


class EnrollmentAccepted(StrictInput):
    message: str = "If you need help accessing an existing registration, contact the merchant for assisted recovery."


class CustomerWalletSession(StrictInput):
    merchant_slug: str
    merchant_name: str
    merchant_name_ar: str | None
    merchant_name_en: str | None
    points: str
    qr_code_data_uri: str


class RegistrationLink(StrictInput):
    url: str
    qr_code_data_uri: str


class RecoveryIssue(StrictInput):
    identity_verified: StrictBool

    @model_validator(mode="after")
    def verified(self) -> Self:
        if not self.identity_verified:
            raise ValueError("Verify the customer's identity before issuing a recovery link.")
        return self


class RecoveryLink(StrictInput):
    recovery_url: str
    expires_at: datetime


class RecoveryConsume(StrictInput):
    token: SecretStr

    @field_validator("token")
    @classmethod
    def check_token(cls, token: SecretStr) -> SecretStr:
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token.get_secret_value()):
            raise ValueError("Invalid recovery token.")
        return token

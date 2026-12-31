import re
from datetime import date, datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    ConfigDict,
    SecretStr,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.core.business_time import BUSINESS_ZONE
from app.features.customers.phone import normalize_phone
from app.features.loyalty.model import ProgramType
from app.features.loyalty.schema import CustomerLoyaltyDetails
from app.features.merchants.schema import WorkspaceDisplayName
from app.features.rewards.schema import VoucherBalance
from app.features.wallet.schema import ApplePassUpdateState, StampStyle
from app.shared.fields import ExactInteger, Name, StrictBool, StrictInput
from app.shared.pagination import CalendarFilters, ListFilters

CustomerPhone = Annotated[
    str,
    StringConstraints(strict=True, min_length=1, max_length=48),
    AfterValidator(normalize_phone),
]
RegistrationCode = Annotated[
    str, StringConstraints(min_length=32, max_length=32, pattern=r"^[a-f0-9]{32}$")
]
CONSENT_VERSION = "promotional-v1"


class CustomerRegistration(StrictInput):
    full_name: Name
    phone: CustomerPhone
    date_of_birth: date | None = None

    @field_validator("date_of_birth", mode="before")
    @classmethod
    def validate_birth_date(cls, value: object) -> date | None:
        if value is None:
            return None
        if isinstance(value, str) and re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value
        ):
            try:
                birth_date = date.fromisoformat(value)
            except ValueError:
                pass
            else:
                if birth_date <= datetime.now(BUSINESS_ZONE).date():
                    return birth_date
        raise ValueError("Enter a valid date of birth on or before today.")


class EnrollmentInput(CustomerRegistration):
    promotional_consent: StrictBool = False
    consent_language: Literal["ar", "en"] = "ar"
    consent_version: Literal["promotional-v1"] = CONSENT_VERSION


class ManualRegistration(CustomerRegistration):
    registration_branch_id: UUID | None = None


class CustomerPatch(StrictInput):
    full_name: Name | None = None
    phone: CustomerPhone | None = None

    @model_validator(mode="after")
    def required_changes(self) -> Self:
        if not self.model_fields_set or any(
            getattr(self, field) is None for field in self.model_fields_set
        ):
            raise ValueError("Provide a name or phone number to change.")
        return self


class CustomerResponse(StrictInput):
    model_config = ConfigDict(from_attributes=True)

    # Stored canonical numbers are already normalized; keep historical records readable
    # if numbering metadata changes in a future dependency release.
    full_name: Name
    phone: str
    id: UUID
    merchant_id: UUID
    registration_branch_id: UUID
    is_active: bool
    created_at: datetime
    updated_at: datetime


class CustomerListRow(CustomerResponse):
    voucher_balance: VoucherBalance | None = None
    points_balance: ExactInteger | None
    branch_name: str
    branch_name_ar: str | None
    branch_name_en: str | None


class SupportCustomerDetail(CustomerResponse):
    points_balance: ExactInteger | None = None
    voucher_balance: VoucherBalance | None = None
    loyalty: CustomerLoyaltyDetails | None = None
    loyalty_code: str | None = None
    branch_names: dict[UUID, WorkspaceDisplayName] | None = None


class CustomerProximityUpdate(StrictInput):
    enabled: StrictBool


class CustomerProximity(CustomerProximityUpdate):
    apple_update: ApplePassUpdateState


class CustomerDetail(SupportCustomerDetail):
    date_of_birth: date | None = None
    proximity: CustomerProximity | None = None


class CustomerFilters(ListFilters, CalendarFilters):
    registration_branch_id: UUID | None = None
    sort_by: Literal["full_name", "phone", "created_at", "points_balance"] = (
        "created_at"
    )


class CustomerCount(StrictInput):
    merchant_id: UUID
    registration_branch_id: UUID | None
    total: int


class EnrollmentPage(StrictInput):
    program_type: ProgramType = ProgramType.POINTS
    merchant_name: str
    merchant_name_ar: str | None
    merchant_name_en: str | None
    branch_name: str
    branch_name_ar: str | None
    branch_name_en: str | None
    has_merchant_logo: bool
    consent_version: Literal["promotional-v1"] = CONSENT_VERSION


class EnrollmentAccepted(StrictInput):
    message: str = "If you need help accessing an existing registration, contact the merchant for assisted recovery."


class CustomerCardAppearance(StrictInput):
    stamp_style: StampStyle | None = None
    has_stamp_image: bool = False
    title: str
    title_ar: str | None
    title_en: str | None
    background_color: str
    foreground_color: str
    has_logo: bool
    has_strip: bool


class CustomerWalletSession(StrictInput):
    voucher_balance: VoucherBalance | None = None
    program_type: ProgramType = ProgramType.POINTS
    merchant_slug: str
    merchant_name: str
    merchant_name_ar: str | None
    merchant_name_en: str | None
    points: str
    qr_code_data_uri: str
    loyalty_code: str | None = None
    promotional_consent: bool
    appearance: CustomerCardAppearance | None = None


class RegistrationLink(StrictInput):
    url: str
    qr_code_data_uri: str


class RecoveryIssue(StrictInput):
    identity_verified: StrictBool

    @model_validator(mode="after")
    def verified(self) -> Self:
        if not self.identity_verified:
            raise ValueError(
                "Verify the customer's identity before issuing a recovery link."
            )
        return self


class RecoveryLink(StrictInput):
    recovery_url: str
    qr_code_data_uri: str
    expires_at: datetime


class RecoveryConsume(StrictInput):
    token: SecretStr

    @field_validator("token")
    @classmethod
    def check_token(cls, token: SecretStr) -> SecretStr:
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token.get_secret_value()):
            raise ValueError("Invalid recovery token.")
        return token

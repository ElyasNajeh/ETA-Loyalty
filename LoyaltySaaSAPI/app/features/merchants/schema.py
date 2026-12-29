from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    StringConstraints,
    model_validator,
)

from app.features.branches.schema import BranchCreate, BranchResponse
from app.features.loyalty.model import ProgramType
from app.features.subscriptions.schema import (
    InitialSubscription,
    PaymentView,
    PeriodView,
)
from app.features.users.schema import Email, MerchantOwnerCreate, UserResponse
from app.shared.bilingual import Language, blank_as_none, validate_optional_pairs
from app.shared.fields import (
    Name,
    Phone,
    StrictInput,
    multiline_text,
    no_control_characters,
)
from app.shared.pagination import ListFilters

BusinessType = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=120),
    AfterValidator(no_control_characters),
]
Description = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=4000),
    AfterValidator(multiline_text),
]
OptionalDescription = Annotated[Description | None, BeforeValidator(blank_as_none)]


def validate_slug(value: str) -> str:
    if not value or any(
        not part or not part.isascii() or not part.isalnum()
        for part in value.split("-")
    ):
        raise ValueError(
            "Use lowercase letters, digits, and separating hyphens for the slug."
        )
    return value


Slug = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_lower=True, max_length=120),
    AfterValidator(validate_slug),
]


class MerchantDetails(StrictInput):
    name_ar: Name
    name_en: Name
    slug: Slug
    business_type_ar: BusinessType
    business_type_en: BusinessType
    phone: Phone | None = None
    email: Email | None = None
    description_ar: OptionalDescription = None
    description_en: OptionalDescription = None

    @model_validator(mode="after")
    def description_pair(self) -> Self:
        validate_optional_pairs(self, ("description",))
        return self


class MerchantCreate(MerchantDetails):
    owner: MerchantOwnerCreate
    first_branch: BranchCreate
    subscription: InitialSubscription | None = None


class MerchantOwnerPatch(StrictInput):
    name_ar: Name | None = None
    name_en: Name | None = None
    business_type_ar: BusinessType | None = None
    business_type_en: BusinessType | None = None
    phone: Phone | None = None
    email: Email | None = None
    description_ar: OptionalDescription = None
    description_en: OptionalDescription = None

    @model_validator(mode="after")
    def required_fields(self) -> Self:
        if not self.model_fields_set or (
            "slug" in self.model_fields_set and getattr(self, "slug", None) is None
        ):
            raise ValueError(
                "Provide changes and keep required merchant fields non-null."
            )
        return self


class MerchantAdminPatch(MerchantOwnerPatch):
    slug: Slug | None = None


class MerchantResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    name_ar: str | None
    name_en: str | None
    slug: str
    business_type: str
    business_type_ar: str | None
    business_type_en: str | None
    phone: str | None
    email: str | None
    description: str | None
    description_ar: str | None
    description_en: str | None
    logo: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class WorkspaceDisplayName(BaseModel):
    name: str
    name_ar: str | None
    name_en: str | None


class EmployeeWorkspaceNames(BaseModel):
    merchant: WorkspaceDisplayName
    branch: WorkspaceDisplayName
    program_type: ProgramType


class OwnerWorkspaceMerchant(MerchantResponse):
    program_type: ProgramType


class MerchantCreated(MerchantResponse):
    owner: UserResponse
    first_branch: BranchResponse
    subscription: PeriodView | None = None
    payment: PaymentView | None = None


class MerchantFilters(ListFilters):
    business_type: BusinessType | None = None
    sort_by: Literal["name", "slug", "created_at"] = "created_at"
    sort_language: Language | None = None

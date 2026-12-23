from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, computed_field, model_validator

from app.core.config import _url
from app.features.marketing.model import CampaignStatus, RecipientStatus, TargetType
from app.shared.bilingual import Language
from app.shared.fields import StrictBool, StrictInput, multiline_text, no_control_characters
from app.shared.pagination import ListFilters


def https_link(value: str) -> str:
    try:
        no_control_characters(value)
        _url(value, {"https"})
    except ValueError:
        raise ValueError("Use an HTTPS link without credentials or a fragment.") from None
    return value


Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80),
                  AfterValidator(no_control_characters)]
Message = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500),
                    AfterValidator(multiline_text)]
Link = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500), AfterValidator(https_link)]
SelectedCustomers = Annotated[list[UUID], Field(max_length=500)]


class CampaignInput(StrictInput):
    title_ar: Title
    title_en: Title
    message_ar: Message
    message_en: Message
    link: Link | None = None
    target_type: TargetType
    target_branch_id: UUID | None = None
    selected_customer_ids: SelectedCustomers = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_targets(self) -> Self:
        self.selected_customer_ids = list(dict.fromkeys(self.selected_customer_ids))
        if ((self.target_branch_id is not None) != (self.target_type == TargetType.BY_BRANCH)
                or bool(self.selected_customer_ids) != (self.target_type == TargetType.SELECTED_CUSTOMERS)):
            raise ValueError("Provide only the branch or customer identifiers required for the targeting mode.")
        return self


class CampaignEdit(CampaignInput):
    scheduled_at: AwareDatetime | None = None


class SubmitCampaign(StrictInput):
    idempotency_key: UUID
    scheduled_at: AwareDatetime | None = None


class PolicyPatch(StrictInput):
    marketing_enabled: StrictBool | None = None
    marketing_daily_limit: Annotated[int, Field(strict=True, gt=0, le=2_147_483_647)] | None = None

    @model_validator(mode="after")
    def validate_changes(self) -> Self:
        if not self.model_fields_set or any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("Provide at least one non-null marketing policy value.")
        return self


class CampaignFilters(ListFilters):
    # ListFilters carries an optional active flag used by other features.
    is_active: Literal[None] = None
    status: CampaignStatus | None = None
    sort_by: Literal["created_at", "scheduled_at", "started_at", "title"] = "created_at"
    sort_language: Language | None = None


class WalletOperationCounts(BaseModel):
    accepted: int = 0
    failed: int = 0
    skipped: int = 0
    pending: int = 0


class CampaignView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    message: str
    title_ar: str | None
    title_en: str | None
    message_ar: str | None
    message_en: str | None
    link: str | None
    target_type: TargetType
    target_branch_id: UUID | None
    created_by_user_id: UUID
    status: CampaignStatus
    scheduled_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    last_error: str | None
    targeted_customers: int = 0
    apple: WalletOperationCounts = Field(default_factory=WalletOperationCounts)
    google: WalletOperationCounts = Field(default_factory=WalletOperationCounts)


class CampaignDetail(CampaignView):
    selected_customer_ids: list[UUID] = Field(default_factory=list)


class RecipientView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    customer_id: UUID
    google_status: RecipientStatus | None
    attempt_count: int
    accepted_at: datetime | None
    last_error: str | None

    @computed_field
    @property
    def apple_status(self) -> str | None:
        return "SKIPPED" if self.google_status is not None else None

    @computed_field
    @property
    def apple_skip_reason(self) -> str | None:
        return "APPLE_MARKETING_UNSUPPORTED" if self.google_status is not None else None


class AudiencePreview(BaseModel):
    targeted_customers: int
    apple_registered_customers: int
    google_reported_saved_customers: int
    google_marketing_eligible_customers: int
    google_delivery_blocker: str | None


class MarketingPolicy(BaseModel):
    marketing_enabled: bool
    marketing_daily_limit: int
    remaining_today: int
    business_timezone: str
    google_wallet_enabled: bool
    google_delivery_blocker: str | None
    apple_marketing_supported: Literal[False] = False

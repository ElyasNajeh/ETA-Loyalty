from datetime import date, datetime, time
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    model_validator,
)

from app.core.config import _url
from app.features.marketing.model import (
    CampaignStatus,
    DeliveryProvider,
    RecipientStatus,
    TargetType,
)
from app.features.merchants.schema import WorkspaceDisplayName
from app.shared.bilingual import Language
from app.shared.fields import (
    MAX_BALANCE,
    IntegerString,
    StrictBool,
    StrictInput,
    exact_integer,
    multiline_text,
    no_control_characters,
    parse_integer_string,
)
from app.shared.pagination import CalendarFilters, ListFilters


def https_link(value: str) -> str:
    try:
        no_control_characters(value)
        _url(value, {"https"})
    except ValueError:
        raise ValueError(
            "Use an HTTPS link without credentials or a fragment."
        ) from None
    return value


Title = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=80),
    AfterValidator(no_control_characters),
]
Message = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=500),
    AfterValidator(multiline_text),
]
Link = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=500),
    AfterValidator(https_link),
]
SelectedCustomers = Annotated[list[UUID], Field(max_length=500)]


BirthdayWindow = Literal["TODAY", "THIS_WEEK", "THIS_MONTH", "UPCOMING"]
CampaignName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=120),
    AfterValidator(no_control_characters),
]
MinimumPoints = Annotated[
    int,
    Field(strict=True, ge=0, le=MAX_BALANCE),
    BeforeValidator(parse_integer_string, json_schema_input_type=int | IntegerString),
    PlainSerializer(exact_integer, return_type=int | IntegerString, when_used="json"),
]


class RecurringSettings(StrictInput):
    delivery_provider: DeliveryProvider = DeliveryProvider.GOOGLE
    enabled: StrictBool
    local_time: time
    title_ar: Title | None = None
    title_en: Title | None = None
    message_ar: Message
    message_en: Message

    @model_validator(mode="after")
    def validate_time(self) -> Self:
        if (
            self.local_time.tzinfo is not None
            or self.local_time.second
            or self.local_time.microsecond
        ):
            raise ValueError("Use a local time with hour and minute.")
        return self


class BirthdaySettings(RecurringSettings):
    days_before: Annotated[int, Field(strict=True, ge=0, le=366)]


class ReactivationSettings(RecurringSettings):
    enabled: StrictBool = False
    inactivity_days: Annotated[int, Field(strict=True, ge=1, le=366)] = 20


class AudienceFilters(StrictInput):
    branch_ids: Annotated[list[UUID], Field(max_length=50)] = Field(
        default_factory=list
    )
    registered_from: date | None = None
    registered_to: date | None = None
    activity_from: date | None = None
    inactive_since: date | None = None
    minimum_points: MinimumPoints | None = None
    minimum_visits: Annotated[int, Field(strict=True, ge=1, le=1_000_000)] | None = None
    eligible_reward_id: UUID | None = None
    birthday: BirthdayWindow | None = None
    upcoming_days: Annotated[int, Field(strict=True, ge=1, le=366)] | None = None

    @model_validator(mode="after")
    def validate_window(self) -> Self:
        self.branch_ids = list(dict.fromkeys(self.branch_ids))
        if (self.birthday == "UPCOMING") != (self.upcoming_days is not None):
            raise ValueError("Specify days only for upcoming birthdays.")
        if (
            self.registered_from
            and self.registered_to
            and self.registered_from > self.registered_to
        ):
            raise ValueError(
                "The last registration date must be on or after the first."
            )
        if self.activity_from and self.inactive_since:
            raise ValueError("Choose either recent activity or inactivity.")
        return self


class AudienceInput(StrictInput):
    audience_filters: AudienceFilters | None = None
    target_type: TargetType
    target_branch_id: UUID | None = None
    selected_customer_ids: SelectedCustomers = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_targets(self) -> Self:
        self.selected_customer_ids = list(dict.fromkeys(self.selected_customer_ids))
        if (self.target_branch_id is not None) != (
            self.target_type == TargetType.BY_BRANCH
        ) or bool(self.selected_customer_ids) != (
            self.target_type == TargetType.SELECTED_CUSTOMERS
        ):
            raise ValueError(
                "Provide only the branch or customer identifiers required for the targeting mode."
            )
        return self


class CampaignInput(AudienceInput):
    delivery_provider: DeliveryProvider = DeliveryProvider.GOOGLE
    name: CampaignName | None = None
    title_ar: Title
    title_en: Title
    message_ar: Message
    message_en: Message
    link: Link | None = None


class CampaignEdit(CampaignInput):
    scheduled_at: AwareDatetime | None = None


class SubmitCampaign(StrictInput):
    idempotency_key: UUID
    scheduled_at: AwareDatetime | None = None


class PolicyPatch(StrictInput):
    marketing_enabled: StrictBool | None = None
    marketing_daily_limit: (
        Annotated[int, Field(strict=True, gt=0, le=2_147_483_647)] | None
    ) = None

    @model_validator(mode="after")
    def validate_changes(self) -> Self:
        if not self.model_fields_set or any(
            getattr(self, name) is None for name in self.model_fields_set
        ):
            raise ValueError("Provide at least one non-null marketing policy value.")
        return self


class CampaignFilters(ListFilters, CalendarFilters):
    # ListFilters carries an optional active flag used by other features.
    is_active: Literal[None] = None
    status: CampaignStatus | None = None
    branch_id: UUID | None = None
    sort_by: Literal["created_at", "scheduled_at", "started_at", "title"] = "created_at"
    sort_language: Language | None = None


class NotificationFilters(ListFilters, CalendarFilters):
    branch_id: UUID | None = None
    campaign_id: UUID | None = None
    customer_id: UUID | None = None
    is_active: Literal[None] = None
    status: RecipientStatus | None = None
    provider: Literal["APPLE", "GOOGLE"] | None = None


class NotificationRow(BaseModel):
    provider: Literal["APPLE", "GOOGLE"] = "GOOGLE"
    campaign_id: UUID
    customer_id: UUID
    branch_id: UUID
    name: str | None
    title: str
    title_ar: str | None
    title_en: str | None
    status: RecipientStatus
    attempt_count: int
    accepted_at: datetime | None
    updated_at: datetime
    reason: str | None = None


class CampaignEvent(BaseModel):
    id: UUID
    action: str
    created_at: datetime


class WalletOperationCounts(BaseModel):
    accepted: int = 0
    failed: int = 0
    skipped: int = 0
    pending: int = 0


class CampaignView(BaseModel):
    source: Literal["MANUAL", "BIRTHDAY", "REACTIVATION", "REWARD"] = "MANUAL"
    birthday_occurrence: date | None = None
    delivery_provider: DeliveryProvider = DeliveryProvider.GOOGLE
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str | None = None
    audience_filters: AudienceFilters | None = None
    target_branches: dict[UUID, WorkspaceDisplayName] = Field(default_factory=dict)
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


class BirthdayScheduleView(BirthdaySettings):
    next_run_at: datetime | None
    last_execution: CampaignView | None = None


class ReactivationScheduleView(ReactivationSettings):
    next_run_at: datetime | None
    last_execution: CampaignView | None = None


class RecipientView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    customer_id: UUID
    google_status: RecipientStatus | None
    attempt_count: int
    accepted_at: datetime | None
    last_error: str | None

    apple_status: RecipientStatus | None = None
    apple_skip_reason: str | None = None
    apple_accepted_at: datetime | None = None


class AudiencePreview(BaseModel):
    targeted_customers: int
    apple_registered_customers: int
    google_reported_saved_customers: int
    google_marketing_eligible_customers: int
    google_delivery_blocker: str | None
    apple_marketing_eligible_customers: int = 0
    apple_delivery_blocker: str | None = None


class MarketingPolicy(BaseModel):
    marketing_enabled: bool
    marketing_daily_limit: int
    remaining_today: int
    business_timezone: str
    google_wallet_enabled: bool
    apple_balance_notifications: bool = False
    google_balance_notifications: bool = False
    google_delivery_blocker: str | None
    apple_marketing_supported: bool = False
    apple_delivery_blocker: str | None = None
    reward_alerts_enabled: bool = False


class RewardAlertSettings(StrictInput):
    enabled: StrictBool

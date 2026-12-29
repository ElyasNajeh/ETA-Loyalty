from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from app.features.loyalty.model import ProgramType

from pydantic import BaseModel, ConfigDict, Field, field_serializer, model_validator

from app.features.analytics.period import DateFilters, Grain, Period, Preset
from app.features.loyalty.model import TransactionType
from app.features.marketing.model import CampaignStatus
from app.features.subscriptions.model import (
    PaymentMethod,
    PaymentType,
    Plan,
    SubscriptionStatus,
)
from app.features.subscriptions.schema import BranchSubscriptionRow
from app.shared.fields import ExactInteger, exact_integer
from app.shared.pagination import Page, PageSize, PaginatedResponse


class MerchantFilters(DateFilters):
    branch_id: UUID | None = None


class MerchantDashboardFilters(MerchantFilters):
    preset: Literal[
        Preset.TODAY,
        Preset.LAST_7_DAYS,
        Preset.LAST_30_DAYS,
        Preset.THIS_YEAR,
        Preset.CUSTOM_RANGE,
    ] = Preset.LAST_30_DAYS

    @model_validator(mode="after")
    def bounded_history(self) -> Self:
        if (
            self.start_date
            and self.end_date
            and (self.end_date - self.start_date).days > 365
        ):
            raise ValueError("Select at most 366 calendar days.")
        return self


class OwnerEmployeeFilters(MerchantFilters):
    employee_id: UUID | None = None


class PageFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page: Page = 1
    page_size: PageSize = 20
    direction: Literal["asc", "desc"] = "desc"


class LoyaltyFilters(MerchantFilters, PageFilters):
    include_transaction_counts: bool = False
    include_reward_counts: bool = False


class RecentFilters(MerchantFilters):
    limit: Annotated[int, Field(ge=1, le=25)] = 8


class CustomerFilters(MerchantFilters, PageFilters):
    sort_by: Literal[
        "visits",
        "earned_points",
        "redemptions",
        "spending",
        "last_visit",
        "registered_at",
    ] = "visits"
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = None


class PerformanceFilters(OwnerEmployeeFilters, PageFilters):
    sort_by: Literal[
        "visits",
        "customers",
        "registrations",
        "earned_points",
        "redeemed_points",
        "redemptions",
        "reversals",
        "last_activity",
        "purchases",
    ] = "visits"
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = None


class BranchFilters(MerchantFilters, PageFilters):
    sort_by: Literal[
        "visits",
        "customers",
        "registrations",
        "earned_points",
        "redeemed_points",
        "redemptions",
        "reversals",
        "last_activity",
        "purchases",
    ] = "visits"
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = None


class LeaderboardFilters(MerchantFilters):
    metric: Literal["registrations", "visits"] = "visits"
    limit: Annotated[int, Field(ge=1, le=25)] = 10


class AdminFilters(DateFilters):
    merchant_id: UUID | None = None
    subscription_status: SubscriptionStatus | None = None


class AdminMerchantFilters(AdminFilters, PageFilters):
    sort_by: Literal["name", "created_at", "coverage_ends_at"] = "created_at"
    sort_language: Literal["ar", "en"] | None = None


class AdminRecentFilters(AdminFilters):
    limit: Annotated[int, Field(ge=1, le=25)] = 8


class AdminWalletFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    merchant_id: UUID | None = None


class MarketingFilters(DateFilters):
    status: CampaignStatus | None = None
    branch_id: UUID | None = None
    include_breakdown: bool = False


class Change(BaseModel):
    current: int | Decimal
    previous: int | Decimal | None
    absolute: int | Decimal | None
    percentage: Decimal | None

    @field_serializer("current", "previous", "absolute", when_used="json")
    def serialize_value(
        self, value: int | Decimal | None
    ) -> int | str | Decimal | None:
        return exact_integer(value) if isinstance(value, int) else value


class Purchases(BaseModel):
    currency: str
    count: int
    total: Change
    average_purchase: Decimal | None
    average_customer_spend: Decimal | None


class Activity(BaseModel):
    program_type: ProgramType = ProgramType.POINTS
    visits: Change
    earned_points: Change
    redeemed_points: Change
    redemptions: Change
    reversals: Change
    customers_served: int
    last_activity: datetime | None


class RecentActivity(BaseModel):
    program_type: ProgramType | None = None
    id: UUID
    at: datetime
    kind: str
    name: str | None = None
    name_ar: str | None = None
    name_en: str | None = None
    amount: Decimal | None = None
    currency: str | None = None
    points_delta: ExactInteger | None = None


class ChartPoint(BaseModel):
    bucket: datetime
    value: int | Decimal
    currency: str | None = None

    @field_serializer("value", when_used="json")
    def serialize_value(self, value: int | Decimal) -> int | str | Decimal:
        return exact_integer(value) if isinstance(value, int) else value


class Series(BaseModel):
    metric: str
    granularity: Grain
    truncated: bool = False
    points: list[ChartPoint]


class MerchantDashboardTransaction(BaseModel):
    id: UUID
    customer_name: str
    branch_name: str
    branch_name_ar: str | None
    branch_name_en: str | None
    transaction_type: TransactionType
    points_delta: ExactInteger
    program_type: ProgramType = ProgramType.POINTS
    created_at: datetime
    purchase_amount: Decimal | None = None
    currency: str | None = None


class MerchantDashboardBranch(BaseModel):
    branch_id: UUID
    branch_name: str
    branch_name_ar: str | None
    branch_name_en: str | None
    is_active: bool
    status: SubscriptionStatus
    coverage_ends_at: datetime | None
    remaining_days: int | None


class MerchantDashboard(BaseModel):
    program_type: ProgramType = ProgramType.POINTS
    period: Period
    total_customers: int
    new_customers: int
    earned_points: ExactInteger
    redeemed_points: ExactInteger
    total_transactions: int
    active_branches: int
    charts: list[Series]
    recent_transactions: list[MerchantDashboardTransaction]
    alerts: list[MerchantDashboardBranch]
    purchases: list[Purchases] = Field(default_factory=list)


class DashboardFilters(DateFilters):
    preset: Literal[
        Preset.TODAY,
        Preset.LAST_7_DAYS,
        Preset.LAST_30_DAYS,
        Preset.LAST_90_DAYS,
        Preset.LAST_6_MONTHS,
        Preset.LAST_12_MONTHS,
        Preset.CUSTOM_RANGE,
    ] = Preset.LAST_30_DAYS

    @model_validator(mode="after")
    def bounded_history(self) -> Self:
        if (
            self.start_date
            and self.end_date
            and (self.end_date - self.start_date).days > 365
        ):
            raise ValueError("Select at most 366 calendar days.")
        return self


class DashboardPayment(BaseModel):
    id: UUID
    batch: bool
    paid_at: datetime
    name: str
    name_ar: str | None
    name_en: str | None
    payment_method: PaymentMethod
    amount: Decimal


class DashboardFinance(BaseModel):
    period: Period
    revenue: Change
    payment_count: int
    average_payment: Decimal | None
    by_plan: dict[str, Decimal]
    by_method: dict[PaymentMethod, Decimal]
    paid_activations: int
    renewals: int
    charts: list[Series]
    recent: list[DashboardPayment]


class DashboardCoverage(BaseModel):
    as_of: datetime
    statuses: dict[SubscriptionStatus, int]
    plans: dict[Plan, int]
    disabled_branches: int
    prepaid_branches: int
    upcoming: dict[int, int]
    trial_endings: int
    attention: list[BranchSubscriptionRow]


class DashboardRegistration(BaseModel):
    merchant_id: UUID
    branch_id: UUID | None
    name: str
    name_ar: str | None
    name_en: str | None
    at: datetime


class DashboardBusinessType(BaseModel):
    name: str
    name_ar: str | None
    name_en: str | None
    count: int


class DashboardMerchantActivity(BaseModel):
    merchant_id: UUID
    name: str
    name_ar: str | None
    name_en: str | None
    customers: int
    effective_visits: int


class DashboardUsage(BaseModel):
    period: Period
    current_points: ExactInteger
    business_types: list[DashboardBusinessType]
    merchant_activity: list[DashboardMerchantActivity]
    charts: list[Series]
    recent_registrations: list[DashboardRegistration]


class Report(BaseModel):
    period: Period
    merchant_id: UUID | None = None
    branch_id: UUID | None = None
    employee_id: UUID | None = None


class SubscriptionSummary(BaseModel):
    status: SubscriptionStatus
    remaining_days: int | None
    coverage_ends_at: datetime | None


class MerchantOverview(Report):
    total_customers: int
    new_customers: Change
    activity: Activity
    purchases: list[Purchases]
    subscription: SubscriptionSummary


class Behavior(BaseModel):
    total_customers: int
    returning_customers: int
    engaged_customers: int
    repeat_customers: int
    repeat_rate: Decimal | None
    average_visits: Decimal | None
    last_visit: datetime | None
    active: int
    at_risk: int
    inactive: int
    never_visited: int


class CustomerRow(BaseModel):
    id: UUID
    name: str
    is_active: bool
    registered_at: datetime
    registration_branch_id: UUID
    visits: int
    earned_points: ExactInteger
    redemptions: int
    last_visit: datetime | None
    behavior: Literal["ACTIVE", "AT_RISK", "INACTIVE", "NEVER_VISITED"]
    purchases: list[Purchases] = Field(default_factory=list)


class RegistrationRow(BaseModel):
    branch_id: UUID
    name: str
    name_ar: str | None
    name_en: str | None
    count: int


class CustomersReport(Report):
    new_customers: Change
    behavior: Behavior
    purchases: list[Purchases]
    customers: PaginatedResponse[CustomerRow]
    registrations_by_branch: PaginatedResponse[RegistrationRow]
    charts: list[Series]


class PerformanceRow(BaseModel):
    id: UUID
    name: str
    name_ar: str | None = None
    name_en: str | None = None
    is_active: bool
    registrations: Change
    activity: Activity
    purchases: list[Purchases] = Field(default_factory=list)
    contribution_percent: dict[str, Decimal | None] = Field(default_factory=dict)


class ActivityBucket(BaseModel):
    bucket: int
    visits: int
    redemptions: int


class PerformanceReport(Report):
    performance: PaginatedResponse[PerformanceRow]
    weekdays: list[ActivityBucket]
    hours: list[ActivityBucket]


class RewardRank(BaseModel):
    reward_id: UUID
    name: str
    name_ar: str | None
    name_en: str | None
    count: int


class LoyaltyReport(Report):
    activity: Activity
    outstanding_points: ExactInteger
    rewards: PaginatedResponse[RewardRank]
    charts: list[Series]
    transaction_counts: dict[TransactionType, int] | None = None
    reward_count: int | None = None
    active_reward_count: int | None = None


class EmployeeOverview(Report):
    program_type: ProgramType | None = None
    registrations: int | None
    visits: int | None
    earned_points: ExactInteger | None
    redeemed_points: ExactInteger | None
    redemptions: int | None
    transactions: int | None
    recent: list[RecentActivity]


class Rank(BaseModel):
    name: str
    rank: int
    count: int
    is_me: bool


class Leaderboard(Report):
    metric: Literal["registrations", "visits"]
    leaders: list[Rank]
    own_rank: Rank | None


class WalletOverview(BaseModel):
    merchant_id: UUID | None = None
    apple_enabled: bool
    apple_push_enabled: bool
    google_enabled: bool
    apple_passes: int
    apple_passes_with_device_registration: int
    google_objects: int
    google_prepared_only: int
    google_provisioned: int
    google_save_links_generated: int
    google_reported_saved: int
    distinct_customers: int
    pending: int
    processing: int
    overdue_pending: int
    failed: int
    last_completed_at: datetime | None
    worker_health: Literal["UNKNOWN"] = "UNKNOWN"


class ProviderResults(BaseModel):
    accepted: int = 0
    failed: int = 0
    skipped: int = 0
    pending: int = 0


class MarketingGroup(BaseModel):
    id: UUID
    name: str
    name_ar: str | None
    name_en: str | None
    recipients: int
    accepted: int
    failed: int


class MarketingOverview(Report):
    total_campaigns: int
    statuses: dict[CampaignStatus, int]
    targeted_recipients: int
    distinct_targeted_customers: int
    apple: ProviderResults
    google: ProviderResults
    activity: list[Series] = Field(default_factory=list)
    campaigns: list[MarketingGroup] = Field(default_factory=list)
    branches: list[MarketingGroup] = Field(default_factory=list)


class AdminOverview(Report):
    merchants: int
    active_merchants: int
    inactive_merchants: int
    new_merchants: Change
    branches: int
    active_branches: int
    inactive_branches: int
    customer_records: int
    new_customer_records: Change
    statuses: dict[SubscriptionStatus, int]
    annual: int
    semiannual: int
    expiring_within_30_days: int
    activity: Activity
    revenue: Change
    currency: Literal["USD"] = "USD"


class MerchantRow(BaseModel):
    merchant_id: UUID
    name: str
    name_ar: str | None
    name_en: str | None
    is_active: bool
    created_at: datetime
    status: SubscriptionStatus
    coverage_ends_at: datetime | None


class RevenueBreakdown(BaseModel):
    all_time: Decimal
    selected: Change
    by_type: dict[PaymentType, Decimal]
    by_method: dict[PaymentMethod, Decimal]
    discounts: Decimal
    paying_merchants: int
    average_per_paying_merchant: Decimal | None
    currency: Literal["USD"] = "USD"
    eligible_expirations: int
    contiguous_renewals: int
    on_time_renewal_rate: Decimal | None


class AdminMerchants(Report):
    merchants: PaginatedResponse[MerchantRow]
    financial: RevenueBreakdown
    charts: list[Series]


class RecentReport(Report):
    items: list[RecentActivity]

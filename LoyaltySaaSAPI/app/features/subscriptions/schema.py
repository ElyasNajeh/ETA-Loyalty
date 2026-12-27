from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    computed_field,
    field_validator,
    model_validator,
)

from app.features.customers.phone import normalize_phone
from app.features.subscriptions.model import (
    PaymentMethod,
    PaymentType,
    Plan,
    SubscriptionStatus,
)
from app.shared.fields import StrictInput, multiline_text
from app.shared.pagination import ListFilters, Page, PageSize, PaginatedResponse

MAX_MONEY = Decimal("9999999999.99")
CENT = Decimal("0.01")


def _amount(value: object, maximum: Decimal = MAX_MONEY) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValueError("Use a decimal string or an integer amount.")
    if isinstance(value, str) and len(value) > 32:
        raise ValueError("Use a finite USD amount with at most two decimal places.")
    try:
        result = Decimal(value)
    except InvalidOperation:
        raise ValueError("Use a valid USD amount.") from None
    if (
        not result.is_finite()
        or result > maximum
        or result < 0
        or result != result.quantize(CENT)
    ):
        raise ValueError(
            "Use a nonnegative USD amount with at most two decimal places."
        )
    return result.quantize(CENT)


Money = Annotated[Decimal, Field(gt=0), BeforeValidator(_amount)]
PaidAmount = Annotated[Decimal, BeforeValidator(_amount)]
Days = Annotated[int, Field(strict=True, ge=1, le=365)]
BranchLimit = Annotated[int, Field(strict=True, gt=0, le=2_147_483_647)]
PaidPlan = Literal[Plan.SEMI_ANNUAL, Plan.ANNUAL]
Purchase = Literal[PaymentType.NEW_SUBSCRIPTION, PaymentType.RENEWAL]
Notes = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=1000),
    BeforeValidator(
        lambda value: multiline_text(value) if isinstance(value, str) else value
    ),
]
_TIMESTAMP = TypeAdapter(AwareDatetime)


def payment_date_or_timestamp(value: object) -> date | datetime:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str) and len(value) == 10 and value[4] == value[7] == "-":
        return date.fromisoformat(value)
    return _TIMESTAMP.validate_python(value)


class SettingsView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    annual_base_price: Decimal
    semiannual_base_price: Decimal
    annual_extra_branch_price: Decimal
    semiannual_extra_branch_price: Decimal
    auto_pricing_max_branches: int
    default_trial_days: int
    updated_at: datetime
    currency: Literal["USD"] = "USD"


class SettingsPatch(StrictInput):
    annual_base_price: Money | None = None
    semiannual_base_price: Money | None = None
    annual_extra_branch_price: Money | None = None
    semiannual_extra_branch_price: Money | None = None
    auto_pricing_max_branches: BranchLimit | None = None
    default_trial_days: Days | None = None
    expected_updated_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def nonempty(self) -> Self:
        fields = self.model_fields_set - {"expected_updated_at"}
        if not fields or any(getattr(self, field) is None for field in fields):
            raise ValueError("Provide at least one non-null setting.")
        return self


class TrialStart(StrictInput):
    days: Days | None = None


CoverageIds = Annotated[list[UUID], Field(min_length=1, max_length=1)]


class TrialSelection(TrialStart):
    branch_ids: CoverageIds | None = None


class TrialExtension(StrictInput):
    days: Days
    branch_id: UUID | None = None
    expected_expires_at: AwareDatetime | None = None


class TrialPreview(BaseModel):
    starts_at: datetime
    expires_at: datetime
    current_expiration: datetime | None = None
    branch_count: int
    cost: Decimal = Decimal("0.00")


class NewMerchantPrice(StrictInput):
    subscription_type: PaidPlan
    agreed_price: Money | None = None


class PurchaseRequest(NewMerchantPrice):
    payment_type: Purchase
    branch_ids: CoverageIds


class UpgradeRequest(StrictInput):
    branch_id: UUID
    agreed_price: Money | None = None


class PaymentConfirmation(StrictInput):
    idempotency_key: UUID
    quote: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    quoted_at: AwareDatetime
    method: PaymentMethod
    amount: PaidAmount
    paid_at: Annotated[AwareDatetime | date, BeforeValidator(payment_date_or_timestamp)]
    notes: Notes | None = None


class ConfirmPurchase(PurchaseRequest):
    payment: PaymentConfirmation


class ConfirmUpgrade(UpgradeRequest):
    payment: PaymentConfirmation


class NewMerchantTrial(TrialStart):
    kind: Literal["TRIAL"]


class NewMerchantPaid(NewMerchantPrice):
    kind: Literal["PAID"]
    payment: PaymentConfirmation


InitialSubscription = Annotated[
    NewMerchantTrial | NewMerchantPaid, Field(discriminator="kind")
]


class FutureCoverage(BaseModel):
    subscription_id: UUID
    starts_at: datetime
    expires_at: datetime
    branch_covered: bool


class QuoteView(BaseModel):
    subscription_type: Plan
    payment_type: PaymentType
    starts_at: datetime
    expires_at: datetime
    branch_count: int
    original_price: Decimal | None
    final_price: Decimal | None
    discount: Decimal
    custom_pricing_required: bool
    currency: Literal["USD"] = "USD"
    quoted_at: datetime
    valid_until: datetime
    quote: str
    other_prepaid_periods: list[FutureCoverage] = Field(default_factory=list)
    more_prepaid_periods: bool = False
    future_upgrade: bool = False
    remaining_days: int | None = None


class PeriodView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    merchant_id: UUID
    subscription_type: Plan
    starts_at: datetime
    expires_at: datetime
    branch_count: int
    original_price: Decimal | None
    final_price: Decimal
    pricing_snapshot: dict
    created_by: UUID
    created_at: datetime
    currency: Literal["USD"] = "USD"


class BranchCoverage(BaseModel):
    id: UUID
    name: str
    name_ar: str | None
    name_en: str | None
    is_active: bool


class CoverageBranch(BranchCoverage):
    covered: bool


class CoverageFilters(ListFilters):
    period_id: UUID | None = None
    covered: bool | None = None
    sort_language: Literal["ar", "en"] | None = None


class PeriodDetail(PeriodView):
    covered_branches: list[BranchCoverage]


class SubscriptionState(BaseModel):
    merchant_id: UUID
    status: SubscriptionStatus
    period: PeriodView | None
    coverage_ends_at: datetime | None
    remaining_days: int | None
    reminder: Literal["EXPIRED", 1, 3, 7, 14, 30] | None = None
    business_timezone: Literal["Asia/Hebron"] = "Asia/Hebron"


class SubscriptionView(SubscriptionState):
    covered_branches: list[BranchCoverage]


class SubscriptionWorkspace(SubscriptionState):
    purchase_type: Purchase
    trial_allowed: bool
    extension_allowed: bool
    business_date: date


class SubscriptionWorkspaceSummary(BaseModel):
    active: int
    trial: int
    expired: int
    inactive: int
    administratively_disabled: int
    upcoming: dict[int, int]


class PaymentView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    merchant_id: UUID
    subscription_id: UUID
    branch_id: UUID | None
    batch_id: UUID | None = None
    payment_type: PaymentType
    payment_method: PaymentMethod
    original_amount: Decimal | None
    amount: Decimal
    paid_at: datetime
    notes: str | None
    recorded_by: UUID
    created_at: datetime
    pricing_snapshot: dict
    currency: Literal["USD"] = "USD"

    @field_validator("pricing_snapshot", mode="before")
    @classmethod
    def public_snapshot(cls, snapshot: dict) -> dict:
        return {key: value for key, value in snapshot.items() if key != "receipt"}

    @computed_field
    @property
    def discount(self) -> Decimal:
        return (
            max(Decimal(0), self.original_amount - self.amount)
            if self.original_amount is not None
            else Decimal(0)
        )


class ConfirmedPurchase(BaseModel):
    subscription: PeriodView
    payment: PaymentView


MAX_BATCH_BRANCHES = 20
BatchAmount = Annotated[
    Decimal,
    BeforeValidator(lambda value: _amount(value, MAX_MONEY * MAX_BATCH_BRANCHES)),
]


class BatchBranch(NewMerchantPrice):
    branch_id: UUID


class BatchRequest(StrictInput):
    branches: Annotated[
        list[BatchBranch], Field(min_length=2, max_length=MAX_BATCH_BRANCHES)
    ]

    @field_validator("branches")
    @classmethod
    def distinct_branches(cls, values: list[BatchBranch]) -> list[BatchBranch]:
        if len({value.branch_id for value in values}) != len(values):
            raise ValueError("Select each branch once.")
        return sorted(values, key=lambda value: value.branch_id)


class BatchLine(BaseModel):
    branch: BranchCoverage
    status: SubscriptionStatus
    current_expiration: datetime | None
    quote: QuoteView | None
    issue: Literal["PREPAID_COVERAGE_CONFLICT"] | None = None


class BatchPreview(BaseModel):
    branches: list[BatchLine]
    total: Decimal | None
    currency: Literal["USD"] = "USD"


class ConfirmBatchBranch(BatchBranch):
    quote: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    quoted_at: AwareDatetime
    amount: PaidAmount


class ConfirmBatch(BatchRequest):
    branches: Annotated[
        list[ConfirmBatchBranch], Field(min_length=2, max_length=MAX_BATCH_BRANCHES)
    ]
    idempotency_key: UUID
    method: PaymentMethod
    paid_at: Annotated[AwareDatetime | date, BeforeValidator(payment_date_or_timestamp)]
    notes: Notes | None = None
    total: BatchAmount


class ConfirmedBatch(BaseModel):
    id: UUID
    merchant_id: UUID
    total: Decimal
    allocations: list[ConfirmedPurchase]
    currency: Literal["USD"] = "USD"


class PlatformPaymentView(PaymentView):
    name: str
    name_ar: str | None
    name_en: str | None
    recorder_name: str
    allocation_branch_id: UUID | None = None
    branch_name: str | None = None
    branch_name_ar: str | None = None
    branch_name_en: str | None = None


class PaymentSummary(BaseModel):
    total: Decimal
    count: int
    cash: Decimal
    bank_transfer: Decimal


class DateRange(StrictInput):
    date_from: date | None = None
    date_to: date | None = None

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("The start date must be on or before the end date.")
        if self.date_to == date.max:
            raise ValueError("Choose an earlier end date.")
        return self


class PaymentFilters(ListFilters, DateRange):
    is_active: Literal[None] = None
    merchant_id: UUID | None = None
    branch_id: UUID | None = None
    batch_id: UUID | None = None
    payment_type: PaymentType | None = None
    payment_method: PaymentMethod | None = None
    sort_by: Literal["paid_at", "amount", "created_at"] = "paid_at"
    sort_direction: Literal["asc", "desc"] = "desc"


class PeriodFilters(ListFilters, DateRange):
    is_active: Literal[None] = None
    merchant_id: UUID | None = None
    branch_id: UUID | None = None
    subscription_type: Plan | None = None
    scheduled: bool | None = None
    sort_by: Literal["starts_at", "expires_at", "created_at"] = "starts_at"
    sort_direction: Literal["asc", "desc"] = "desc"


class MerchantSubscriptionFilters(ListFilters, DateRange):
    status: SubscriptionStatus | None = None
    remaining_days_max: Annotated[int, Field(ge=0, le=3660)] | None = None
    subscription_type: Plan | None = None
    sort_by: Literal["name", "coverage_ends_at"] = "coverage_ends_at"
    sort_language: Literal["ar", "en"] | None = None


class MerchantSubscriptionRow(BaseModel):
    merchant_id: UUID
    name: str
    name_ar: str | None
    name_en: str | None
    whatsapp_phone: str | None = None
    is_active: bool
    status: SubscriptionStatus
    subscription_type: Plan | None
    expires_at: datetime | None
    starts_at: datetime | None
    original_price: Decimal | None
    final_price: Decimal | None
    coverage_ends_at: datetime | None
    remaining_days: int | None
    branch_count: int

    @field_validator("whatsapp_phone")
    @classmethod
    def valid_contact(cls, value: str | None) -> str | None:
        try:
            return normalize_phone(value) if value else None
        except ValueError:
            return None


class BranchSubscriptionFilters(MerchantSubscriptionFilters):
    merchant_id: UUID | None = None
    sort_by: Literal["name", "branch_name", "coverage_ends_at"] = "coverage_ends_at"


class BranchSubscriptionRow(MerchantSubscriptionRow):
    branch_id: UUID
    branch_name: str
    branch_name_ar: str | None
    branch_name_en: str | None
    merchant_active: bool
    prepaid_starts_at: datetime | None


class OwnerBranchFilters(BranchSubscriptionFilters):
    branch_id: UUID | None = None


class OwnerBranchSubscription(BaseModel):
    branch_id: UUID
    branch_name: str
    branch_name_ar: str | None
    branch_name_en: str | None
    address: str
    address_ar: str | None
    address_en: str | None
    phone: str | None
    is_active: bool
    status: SubscriptionStatus
    subscription_type: Plan | None
    starts_at: datetime | None
    expires_at: datetime | None
    coverage_ends_at: datetime | None
    prepaid_starts_at: datetime | None
    remaining_days: int | None


class BranchSubscriptionWorkspace(SubscriptionWorkspace):
    branch: BranchCoverage
    merchant_active: bool
    prepaid_starts_at: datetime | None


class RevenueByMerchant(BaseModel):
    merchant_id: UUID
    name: str
    name_ar: str | None
    name_en: str | None
    amount: Decimal
    payment_count: int


class RevenueMonth(BaseModel):
    month: date
    amount: Decimal
    payment_count: int


class AnalyticsFilters(DateRange):
    page: Page = 1
    page_size: PageSize = 20


class SubscriptionAnalytics(BaseModel):
    currency: Literal["USD"] = "USD"
    as_of: datetime
    revenue: Decimal
    discounts: Decimal
    payment_count: int
    average_payment: Decimal
    revenue_by_type: dict[PaymentType, Decimal]
    revenue_by_method: dict[PaymentMethod, Decimal]
    revenue_by_merchant: PaginatedResponse[RevenueByMerchant]
    monthly_revenue: list[RevenueMonth]
    total_merchants: int
    administratively_disabled_merchants: int
    statuses: dict[SubscriptionStatus, int]
    upcoming_30_day_expirations: int
    current_paid_plans: dict[Plan, int]
    historical_periods: dict[Plan, int]
    renewal_count: int
    covered_branches: int

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.features.loyalty.model import (
    EarningMode,
    ProgramType,
    RoundingMode,
    TransactionType,
)
from app.features.rewards.schema import RewardSnapshot, VoucherBalance
from app.shared.fields import (
    MAX_BALANCE,
    ExactInteger,
    IntegerString,
    Money,
    PositiveMoney,
    Search,
    StrictBool,
    StrictInput,
    multiline_text,
    parse_integer_string,
)
from app.shared.pagination import (
    CalendarFilters,
    ListFilters,
    Page,
    PageSize,
    PaginatedResponse,
)

MAX_RULE_POINTS = 2**31 - 1

# SIX ISO 4217 List One, published 2026-09-17. XTS and XXX designate testing and no currency.
_CURRENCIES = frozenset(
    """
AED AFN ALL AMD AOA ARS AUD AWG AZN BAM BBD BDT BHD BIF BMD BND BOB BOV BRL BSD BTN BWP BYN BZD
CAD CDF CHE CHF CHW CLF CLP CNY COP COU CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP
GBP GEL GHS GIP GMD GNF GTQ GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF
KPW KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MXV
MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG
SEK SGD SHP SLE SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD USN UYI
UYU UYW UZS VED VES VND VUV WST XAD XAF XAG XAU XBA XBB XBC XBD XCD XCG XDR XOF XPD XPF XPT XSU
XUA YER ZAR ZMW ZWG
""".split()
)


def validate_currency(code: str) -> str:
    if code not in _CURRENCIES:
        raise ValueError("Use a current ISO 4217 currency code.")
    return code


Currency = Annotated[
    str,
    StringConstraints(min_length=3, max_length=3, pattern=r"^[A-Z]{3}$"),
    AfterValidator(validate_currency),
]


RulePoints = Annotated[int, Field(strict=True, gt=0, le=MAX_RULE_POINTS)]
LoyaltyCode = Annotated[
    str, StringConstraints(min_length=32, max_length=32, pattern=r"^[0-9a-f]{32}$")
]


class SettingsPatch(StrictInput):
    earning_mode: EarningMode | None = None
    purchase_amount_per_rule: PositiveMoney | None = None
    points_per_rule: RulePoints | None = None
    rounding_mode: RoundingMode | None = None
    currency: Currency | None = None
    minimum_purchase_amount: Money | None = None
    maximum_points_per_transaction: RulePoints | None = None
    allow_cross_branch_redemption: StrictBool | None = None

    @model_validator(mode="after")
    def reject_null_settings(self) -> Self:
        for field in self.model_fields_set - {"maximum_points_per_transaction"}:
            if getattr(self, field) is None:
                raise ValueError(f"{field} requires a value.")
        return self


class ProgramSwitch(StrictInput):
    program_type: ProgramType
    expected_version: Annotated[int, Field(strict=True, gt=0, le=MAX_RULE_POINTS)]


class SettingsSnapshot(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    program_type: ProgramType = ProgramType.POINTS
    earning_mode: EarningMode
    purchase_amount_per_rule: Decimal
    points_per_rule: int
    rounding_mode: RoundingMode
    currency: str
    minimum_purchase_amount: Decimal
    maximum_points_per_transaction: int | None
    version: int
    allow_cross_branch_redemption: bool = True


class SettingsResponse(SettingsSnapshot):
    merchant_id: UUID
    created_at: datetime
    updated_at: datetime


PhoneLookup = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=48)
]


class CustomerLookup(StrictInput):
    loyalty_code: LoyaltyCode | None = None
    phone: PhoneLookup | None = None

    @model_validator(mode="after")
    def require_identifier(self) -> Self:
        if (self.loyalty_code is None) == (self.phone is None):
            raise ValueError("Provide one card code or phone number.")
        return self


class CustomerIdentity(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    full_name: str
    loyalty_code: str | None = Field(default=None, exclude_if=lambda code: code is None)
    points_balance: ExactInteger | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    voucher_balance: VoucherBalance | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class ProductQuantity(StrictInput):
    product_id: UUID
    quantity: RulePoints


class PurchasedProduct(ProductQuantity):
    name: str
    name_ar: str
    name_en: str


class PreviewInput(StrictInput):
    customer_id: UUID
    branch_id: UUID | None = None
    purchase_amount: Money | None = None
    manual_points: (
        Annotated[int, Field(strict=True, ge=0, le=MAX_RULE_POINTS)] | None
    ) = None
    purchase_quantity: RulePoints | None = None
    products: Annotated[list[ProductQuantity], Field(max_length=30)] = Field(
        default_factory=list
    )


class EarnInput(PreviewInput):
    settings_version: Annotated[int, Field(strict=True, gt=0, le=MAX_RULE_POINTS)]
    expected_balance_before: Annotated[
        int,
        Field(strict=True, ge=0, le=MAX_BALANCE),
        BeforeValidator(
            parse_integer_string, json_schema_input_type=int | IntegerString
        ),
    ]
    idempotency_key: UUID


class PreviewResponse(BaseModel):
    customer: CustomerIdentity
    branch_id: UUID
    balance_before: ExactInteger
    calculated_points: ExactInteger
    balance_after: ExactInteger
    purchase_amount: Decimal | None
    purchase_quantity: int | None = None
    currency: str
    settings_version: int
    program_type: ProgramType = ProgramType.POINTS
    products: list[PurchasedProduct] = Field(default_factory=list)


class ReversalInput(StrictInput):
    branch_id: UUID | None = None
    reason: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=500),
        AfterValidator(multiline_text),
    ]
    idempotency_key: UUID
    benefit_reversed_confirmed: StrictBool | None = None


class TransactionAllocation(BaseModel):
    branch_id: UUID
    points_delta: ExactInteger


class TransactionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    merchant_id: UUID
    branch_id: UUID
    customer_id: UUID
    actor_user_id: UUID
    transaction_type: TransactionType
    purchase_amount: Decimal | None
    purchase_quantity: int | None = None
    currency: str
    points_delta: ExactInteger
    balance_before: ExactInteger
    balance_after: ExactInteger
    settings_snapshot: SettingsSnapshot
    program_type: ProgramType = ProgramType.POINTS
    product_snapshot: list[PurchasedProduct] | None = None
    reversed_transaction_id: UUID | None
    reversal_reason: str | None
    idempotency_key: UUID
    created_at: datetime
    reward_id: UUID | None = None
    reward_snapshot: RewardSnapshot | None = None
    allocations: list[TransactionAllocation] = Field(default_factory=list)
    customer_name: str | None = None
    actor_name: str | None = None
    branch_name: str | None = None
    branch_name_ar: str | None = None
    branch_name_en: str | None = None


class TransactionFilters(StrictInput, CalendarFilters):
    program_type: ProgramType | None = None
    page: Page = 1
    page_size: PageSize = 20
    branch_id: UUID | None = None
    customer_id: UUID | None = None
    customer_search: Search | None = None
    actor_search: Search | None = None
    search: (
        Annotated[
            str,
            StringConstraints(
                strip_whitespace=True,
                min_length=1,
                max_length=36,
                pattern=r"^[a-fA-F0-9-]+$",
            ),
        ]
        | None
    ) = None
    include_customer_names: bool = False
    include_labels: bool = False
    include_summary: bool = False
    transaction_type: TransactionType | None = None
    created_from: AwareDatetime | None = None
    created_before: AwareDatetime | None = None
    sort_by: Literal["created_at", "points_delta"] = "created_at"
    sort_direction: Literal["asc", "desc"] = "desc"

    @model_validator(mode="after")
    def validate_date_range(self) -> Self:
        if (
            self.created_from
            and self.created_before
            and self.created_from >= self.created_before
        ):
            raise ValueError("Use an increasing date range.")
        return self


class RecordedPurchases(BaseModel):
    currency: str
    total_amount: Decimal


class TransactionSummary(BaseModel):
    program_type: ProgramType = ProgramType.POINTS
    earned_points: ExactInteger
    redeemed_points: ExactInteger
    net_points: ExactInteger
    recorded_purchases: list[RecordedPurchases] = Field(default_factory=list)


class TransactionsPage(PaginatedResponse[TransactionResponse]):
    summary: TransactionSummary | None = None


class PurchaseStatistics(BaseModel):
    currency: str
    purchase_count: int
    total_amount: Decimal
    average_amount: Decimal


class LoyaltyStatistics(BaseModel):
    last_visit_at: datetime | None
    total_visits: int
    total_effective_earned_points: ExactInteger
    purchases_by_currency: list[PurchaseStatistics]
    visited_branch_ids: list[UUID]
    total_effective_redeemed_points: ExactInteger
    effective_redemption_count: int


class BranchBalance(BaseModel):
    branch_id: UUID
    points_balance: ExactInteger


class CustomerLoyaltyDetails(LoyaltyStatistics):
    points_balance: ExactInteger
    history: PaginatedResponse[TransactionResponse]
    branch_balances: list[BranchBalance]
    redemption_branch_id: UUID | None
    redeemable_balance: ExactInteger | None
    redemption_history: PaginatedResponse[TransactionResponse]


ProductName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]


class ProductInput(StrictInput):
    name_ar: ProductName
    name_en: ProductName
    branch_id: UUID | None = None
    is_active: StrictBool = True


class ProductResponse(ProductInput):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str


class ProductFilters(ListFilters):
    branch_id: UUID | None = None
    for_earning: bool = False

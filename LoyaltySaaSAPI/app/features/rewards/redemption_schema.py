from datetime import datetime, timezone
from typing import Annotated, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.features.loyalty.model import ProgramType
from app.features.loyalty.schema import (
    MAX_RULE_POINTS,
    CustomerIdentity,
    LoyaltyCode,
    PhoneLookup,
)
from app.features.rewards.schema import RewardResponse
from app.shared.fields import ExactInteger, Search, StrictInput
from app.shared.pagination import Page, PageSize, PaginatedResponse


class RedemptionLookup(StrictInput):
    loyalty_code: LoyaltyCode | None = None
    phone: PhoneLookup | None = None
    search: Search | None = None
    page: Page = 1
    page_size: PageSize = 20

    @model_validator(mode="after")
    def validate_identifier(self) -> Self:
        if (
            sum(
                value is not None
                for value in (self.loyalty_code, self.phone, self.search)
            )
            != 1
        ):
            raise ValueError(
                "Provide a card code, phone number, or customer search term."
            )
        return self


WholeVoucherAmount = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,32}$")]


class RedemptionPreviewInput(StrictInput):
    customer_id: UUID
    branch_id: UUID | None = None
    reward_id: UUID | None = None
    voucher_amount: WholeVoucherAmount | None = None

    @model_validator(mode="after")
    def validate_voucher(self) -> Self:
        if self.voucher_amount is not None and self.reward_id is None:
            raise ValueError("Select a reward before requesting a voucher quote.")
        return self

    page: Page = 1
    page_size: PageSize = 20


class ConfirmRedemption(StrictInput):
    customer_id: UUID
    reward_id: UUID
    voucher_amount: WholeVoucherAmount | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    branch_id: UUID | None = None
    settings_version: Annotated[int, Field(strict=True, gt=0, le=MAX_RULE_POINTS)]
    reward_revision: AwareDatetime
    balance_revision: Annotated[
        str, StringConstraints(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    ]
    idempotency_key: UUID

    @field_validator("reward_revision")
    @classmethod
    def canonical_revision(cls, revision: datetime) -> datetime:
        return revision.astimezone(timezone.utc)


class RewardEligibility(RewardResponse):
    eligible: bool
    maximum_voucher_amount: str | None = None


class RedemptionPreview(BaseModel):
    program_type: ProgramType = ProgramType.POINTS
    customer: CustomerIdentity
    branch_id: UUID
    points_balance: ExactInteger
    redeemable_balance: ExactInteger
    rewards: PaginatedResponse[RewardEligibility]
    selected_reward: RewardEligibility | None
    voucher_amount: str | None = None
    points_to_deduct: ExactInteger | None = None
    remaining_voucher_amount: str | None = None
    expected_remaining_balance: ExactInteger | None
    settings_version: int
    reward_revision: AwareDatetime | None
    balance_revision: str
    allow_cross_branch_redemption: bool

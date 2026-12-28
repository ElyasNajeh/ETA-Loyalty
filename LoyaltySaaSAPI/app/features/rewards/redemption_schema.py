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


class RedemptionPreviewInput(StrictInput):
    customer_id: UUID
    branch_id: UUID | None = None
    reward_id: UUID | None = None
    page: Page = 1
    page_size: PageSize = 20


class ConfirmRedemption(StrictInput):
    customer_id: UUID
    reward_id: UUID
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


class RedemptionPreview(BaseModel):
    program_type: ProgramType = ProgramType.POINTS
    customer: CustomerIdentity
    branch_id: UUID
    points_balance: ExactInteger
    redeemable_balance: ExactInteger
    rewards: PaginatedResponse[RewardEligibility]
    selected_reward: RewardEligibility | None
    expected_remaining_balance: ExactInteger | None
    settings_version: int
    reward_revision: AwareDatetime | None
    balance_revision: str
    allow_cross_branch_redemption: bool

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.features.loyalty.model import ProgramType
from app.features.rewards.model import RewardType
from app.shared.bilingual import Language, blank_as_none, validate_optional_pairs
from app.shared.fields import (
    MAX_BALANCE,
    ExactInteger,
    IntegerString,
    Name,
    PositiveMoney,
    StrictBool,
    StrictInput,
    multiline_text,
    parse_integer_string,
)
from app.shared.pagination import ListFilters

MONETARY_TYPES = frozenset({RewardType.VOUCHER, RewardType.FIXED_DISCOUNT})
NO_VALUE_TYPES = frozenset({RewardType.FREE_ITEM, RewardType.CUSTOM})
Description = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=4000),
    AfterValidator(multiline_text),
]
OptionalDescription = Annotated[Description | None, BeforeValidator(blank_as_none)]
RewardPoints = Annotated[
    int,
    Field(strict=True, gt=0, le=MAX_BALANCE),
    BeforeValidator(parse_integer_string, json_schema_input_type=int | IntegerString),
]


def validate_reward_value(kind: RewardType, amount: Decimal | None) -> None:
    if kind in NO_VALUE_TYPES:
        if amount is not None:
            raise ValueError("This reward type does not accept a value.")
    elif amount is None:
        raise ValueError("This reward type requires a value.")
    elif kind == RewardType.PERCENTAGE_DISCOUNT and amount > 100:
        raise ValueError("Percentage rewards cannot exceed 100.")


class RewardCreate(StrictInput):
    name_ar: Name
    name_en: Name
    description_ar: OptionalDescription = None
    description_en: OptionalDescription = None
    reward_type: RewardType
    points_required: RewardPoints
    reward_value: PositiveMoney | None = None
    is_active: StrictBool = True
    replace_active_reward_id: UUID | None = None

    @model_validator(mode="after")
    def validate_value(self) -> Self:
        if self.replace_active_reward_id is not None and not self.is_active:
            raise ValueError("Replacement requires activation.")
        validate_optional_pairs(self, ("description",))
        validate_reward_value(self.reward_type, self.reward_value)
        return self


class RewardPatch(StrictInput):
    name_ar: Name | None = None
    name_en: Name | None = None
    description_ar: OptionalDescription = None
    description_en: OptionalDescription = None
    reward_type: RewardType | None = None
    points_required: RewardPoints | None = None
    reward_value: PositiveMoney | None = None
    is_active: StrictBool | None = None
    replace_active_reward_id: UUID | None = None

    @model_validator(mode="after")
    def validate_changes(self) -> Self:
        if self.replace_active_reward_id is not None and self.is_active is not True:
            raise ValueError("Replacement requires explicit activation.")
        required = self.model_fields_set & {
            "reward_type",
            "points_required",
            "is_active",
        }
        if not self.model_fields_set or any(
            getattr(self, field) is None for field in required
        ):
            raise ValueError(
                "Provide changes and keep required reward fields non-null."
            )
        return self


class VoucherBalance(BaseModel):
    amount: str
    currency: str
    branch_id: UUID
    branch_name: str | None = None
    branch_name_ar: str | None = None
    branch_name_en: str | None = None


class RewardSnapshot(BaseModel):
    program_type: ProgramType = ProgramType.POINTS
    model_config = ConfigDict(from_attributes=True)

    name: str
    description: str | None
    name_ar: str | None = None
    name_en: str | None = None
    description_ar: str | None = None
    description_en: str | None = None
    reward_type: RewardType
    points_required: ExactInteger
    reward_value: Decimal | None
    currency: str | None
    redeemed_value: Decimal | None = None


class RewardResponse(RewardSnapshot):
    id: UUID
    merchant_id: UUID
    image_path: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class RewardFilters(ListFilters):
    reward_type: RewardType | None = None
    sort_by: Literal["created_at", "name", "points_required"] = "created_at"
    sort_language: Language | None = None

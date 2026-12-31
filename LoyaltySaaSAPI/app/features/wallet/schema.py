from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.features.branches.schema import WorkingHours
from app.features.loyalty.model import EarningMode, ProgramType, RoundingMode
from app.features.rewards.model import RewardType
from app.features.wallet.model import BranchCardDesign, CardDesign
from app.shared.fields import ExactInteger
from app.shared.pagination import PaginatedResponse

Color = Annotated[str, StringConstraints(pattern=r"^#[a-fA-F0-9]{6}$", to_upper=True)]
CardTitle = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=80,
        pattern=r"^[^\x00-\x1f\x7f]+$",
    ),
]
Slug = Annotated[
    str, StringConstraints(max_length=120, pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")
]
ImageKey = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}[.]png$")]


class DesignPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    card_title_ar: CardTitle | None = None
    card_title_en: CardTitle | None = None
    background_color: Color | None = None
    foreground_color: Color | None = None
    label_color: Color | None = None

    @model_validator(mode="after")
    def reject_null(self) -> Self:
        if any(
            getattr(self, name) is None
            for name in self.model_fields_set
            if name
            not in {
                "card_title_ar",
                "card_title_en",
                "stamp_style",
                "notification_title",
            }
        ):
            raise ValueError("Card title and colors cannot be null.")
        return self


class DesignResponse(BaseModel):
    card_title: str
    card_title_ar: str | None
    card_title_en: str | None
    background_color: str
    foreground_color: str
    label_color: str
    has_strip_image: bool
    updated_at: datetime

    @classmethod
    def from_design(cls, design: CardDesign | BranchCardDesign) -> Self:
        return cls(
            card_title=design.card_title,
            card_title_ar=design.card_title_ar,
            card_title_en=design.card_title_en,
            background_color=design.background_color,
            foreground_color=design.foreground_color,
            label_color=design.label_color,
            has_strip_image=design.strip_image_path is not None,
            updated_at=design.updated_at,
        )


StampIcon = Literal[
    "coffee",
    "croissant",
    "burger",
    "pizza",
    "iceCream",
    "cake",
    "shoppingBag",
    "shirt",
    "gift",
    "scissors",
    "car",
    "star",
    "heart",
    "stamp",
]


class StampStyle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    icons: Annotated[list[StampIcon], Field(min_length=1, max_length=6)]
    earned_color: Color
    unearned_color: Color
    visible_positions: Annotated[int, Field(strict=True, ge=1, le=12)] = 10
    shape: Literal["circle", "rounded_square"] = "circle"
    layout: Literal["balanced", "two_rows"] = "balanced"
    background_color: Color | None = None
    border_color: Color | None = None
    spacing_percent: Annotated[int, Field(strict=True, ge=10, le=30)] = 20
    icon_size_percent: Annotated[int, Field(strict=True, ge=45, le=85)] = 65


class NotificationTitle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    en: CardTitle
    ar: CardTitle


class BranchDesignChanges(DesignPatch):
    remove_logo: bool = False
    remove_strip: bool = False
    remove_stamp: bool = False
    stamp_style: StampStyle | None = None
    notification_title: NotificationTitle | None = None


class BranchDesignResponse(DesignResponse):
    program_type: ProgramType = ProgramType.POINTS
    has_stamp_image: bool = False
    stamp_style: StampStyle | None = None
    notification_title: NotificationTitle | None = None
    stamp_threshold: ExactInteger | None = None
    customized: bool
    has_logo: bool
    has_custom_logo: bool
    has_custom_strip: bool


ApplePassUpdateState = Literal[
    "not_registered", "unavailable", "idle", "queued", "processed", "failed"
]


class GoogleWalletStatus(BaseModel):
    available: bool
    class_created_at: datetime | None
    class_review: str | None
    object_created_at: datetime | None
    object_provisioned: bool
    last_save_link_at: datetime | None
    last_reported_has_users: bool | None
    synchronization: Literal["not_created", "pending", "current", "failed"]


class WalletStatus(BaseModel):
    pass_created_at: datetime | None
    device_registration_reported: bool
    active: bool
    google: GoogleWalletStatus


class WalletCapabilities(BaseModel):
    apple_available: bool
    google_available: bool
    google_supports_text_and_label_colors: Literal[False] = False


class GoogleSaveResponse(BaseModel):
    save_url: str


class PublicReward(BaseModel):
    program_type: ProgramType = ProgramType.POINTS
    name: str
    description: str | None
    name_ar: str | None
    name_en: str | None
    description_ar: str | None
    description_en: str | None
    reward_type: RewardType
    points_required: ExactInteger
    reward_value: Decimal | None
    currency: str | None
    image_url: str | None


class CustomerRewardProgress(PublicReward):
    maximum_voucher_amount: str | None = None
    id: UUID
    eligible: bool
    remaining_points: ExactInteger


class CustomerRewards(BaseModel):
    program_type: ProgramType = ProgramType.POINTS
    redeemable_balance: ExactInteger
    rewards: PaginatedResponse[CustomerRewardProgress]


class PushToken(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pushToken: Annotated[
        str, StringConstraints(pattern=r"^(?:[a-fA-F0-9]{2}){1,128}$", to_lower=True)
    ]


class AppleLog(BaseModel):
    model_config = ConfigDict(extra="forbid")

    logs: Annotated[
        list[Annotated[str, StringConstraints(max_length=1024)]], Field(max_length=32)
    ]


class SerialNumbers(BaseModel):
    serialNumbers: list[str]
    lastUpdated: str


class PublicProgramBranch(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    name: str
    name_ar: str | None
    name_en: str | None
    address: str
    address_ar: str | None
    address_en: str | None
    working_hours: WorkingHours | None
    phone: str | None


class PublicProgram(BaseModel):
    name: str
    name_ar: str | None
    name_en: str | None
    description: str | None
    description_ar: str | None
    description_en: str | None
    phone: str | None
    email: str | None
    has_logo: bool
    background_color: str | None
    program_type: ProgramType
    earning_mode: EarningMode
    points_per_rule: int
    currency: str
    purchase_amount_per_rule: Decimal
    minimum_purchase_amount: Decimal
    maximum_points_per_transaction: int | None
    rounding_mode: RoundingMode
    allow_cross_branch_redemption: bool
    branches: PaginatedResponse[PublicProgramBranch]

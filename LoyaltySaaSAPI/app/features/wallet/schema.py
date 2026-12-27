from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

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
            if name not in {"card_title_ar", "card_title_en"}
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


class BranchDesignChanges(DesignPatch):
    remove_logo: bool = False
    remove_strip: bool = False


class BranchDesignResponse(DesignResponse):
    customized: bool
    has_logo: bool
    has_custom_logo: bool
    has_custom_strip: bool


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
    id: UUID
    eligible: bool
    remaining_points: ExactInteger


class CustomerRewards(BaseModel):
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

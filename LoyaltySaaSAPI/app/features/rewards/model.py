from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import ENUM
from sqlalchemy.orm import Mapped, mapped_column

from app.db.database import Base
from app.features.loyalty.model import ProgramType, program_type_column
from app.shared.bilingual import translation_constraint


class RewardType(StrEnum):
    FREE_ITEM = "FREE_ITEM"
    VOUCHER = "VOUCHER"
    PERCENTAGE_DISCOUNT = "PERCENTAGE_DISCOUNT"
    FIXED_DISCOUNT = "FIXED_DISCOUNT"
    CUSTOM = "CUSTOM"


class Reward(Base):
    __tablename__ = "rewards"
    __table_args__ = (
        translation_constraint("rewards", "name", 200),
        translation_constraint("rewards", "description", 4000),
        UniqueConstraint("merchant_id", "id", name="uq_rewards_merchant_id_id"),
        CheckConstraint("btrim(name) <> ''", name="ck_rewards_name"),
        CheckConstraint("points_required > 0", name="ck_rewards_points"),
        CheckConstraint("image_path ~ '^[0-9a-f]{32}[.]png$'", name="ck_rewards_image"),
        CheckConstraint(
            "(reward_type IN ('FREE_ITEM', 'CUSTOM') AND reward_value IS NULL AND currency IS NULL) OR "
            "(reward_type = 'PERCENTAGE_DISCOUNT' AND reward_value IS NOT NULL AND reward_value > 0 "
            "AND reward_value <= 100 AND currency IS NULL) OR "
            "(reward_type IN ('VOUCHER', 'FIXED_DISCOUNT') AND reward_value IS NOT NULL AND reward_value > 0 "
            "AND reward_value <> 'NaN' AND currency IS NOT NULL AND currency ~ '^[A-Z]{3}$')",
            name="ck_rewards_value",
        ),
        Index(
            "uq_rewards_active_merchant",
            "merchant_id",
            unique=True,
            postgresql_where=text("is_active"),
        ),
        Index("ix_rewards_merchant_created", "merchant_id", "created_at", "id"),
        Index(
            "ix_rewards_public_created",
            "merchant_id",
            "created_at",
            "id",
            postgresql_where=text("is_active"),
        ),
        Index(
            "ix_rewards_public_image",
            "merchant_id",
            "image_path",
            postgresql_where=text("is_active AND image_path IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    merchant_id: Mapped[UUID] = mapped_column(
        ForeignKey("merchants.id", name="fk_rewards_merchant", ondelete="RESTRICT"),
    )
    name: Mapped[str] = mapped_column(String(200))
    name_ar: Mapped[str | None] = mapped_column(String(200))
    name_en: Mapped[str | None] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    description_ar: Mapped[str | None] = mapped_column(Text)
    description_en: Mapped[str | None] = mapped_column(Text)
    reward_type: Mapped[RewardType] = mapped_column(
        ENUM(RewardType, name="reward_type")
    )
    image_path: Mapped[str | None] = mapped_column(String(36))
    program_type: Mapped[ProgramType] = mapped_column(
        program_type_column, server_default="POINTS"
    )
    points_required: Mapped[int] = mapped_column(BigInteger)
    reward_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    currency: Mapped[str | None] = mapped_column(String(3))
    is_active: Mapped[bool] = mapped_column(server_default=true())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.statement_timestamp(),
    )

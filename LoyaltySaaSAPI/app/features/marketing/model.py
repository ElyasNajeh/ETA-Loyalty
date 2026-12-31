from datetime import date, datetime, time
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ENUM, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.database import Base
from app.shared.bilingual import translation_constraint


class TargetType(StrEnum):
    ALL_CUSTOMERS = "ALL_CUSTOMERS"
    BY_BRANCH = "BY_BRANCH"
    SELECTED_CUSTOMERS = "SELECTED_CUSTOMERS"


class CampaignStatus(StrEnum):
    DRAFT = "DRAFT"
    SCHEDULED = "SCHEDULED"
    SENDING = "SENDING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class RecipientStatus(StrEnum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    ACCEPTED = "ACCEPTED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


class DeliveryProvider(StrEnum):
    GOOGLE = "GOOGLE"
    APPLE = "APPLE"
    BOTH = "BOTH"


DELIVERY_CHANNELS = "delivery_provider IN ('GOOGLE', 'APPLE', 'BOTH')"


_CAMPAIGN_STATE = (
    "(status = 'DRAFT' AND execution_key IS NULL AND scheduled_at IS NULL AND started_at IS NULL AND completed_at IS NULL) OR "
    "(status = 'SCHEDULED' AND execution_key IS NOT NULL AND started_at IS NULL AND completed_at IS NULL) OR "
    "(status = 'SENDING' AND execution_key IS NOT NULL AND started_at IS NOT NULL AND completed_at IS NULL) OR "
    "(status = 'COMPLETED' AND execution_key IS NOT NULL AND started_at IS NOT NULL AND completed_at >= started_at "
    "AND completed_at IS NOT NULL) OR (status = 'FAILED' AND execution_key IS NOT NULL AND completed_at IS NOT NULL "
    "AND (started_at IS NULL OR completed_at >= started_at)) OR "
    "(status = 'CANCELLED' AND started_at IS NULL AND completed_at IS NOT NULL)"
)


class Campaign(Base):
    __tablename__ = "marketing_campaigns"
    __table_args__ = (
        translation_constraint("marketing_campaigns", "title", 80),
        translation_constraint("marketing_campaigns", "message", 500),
        UniqueConstraint("merchant_id", "id", name="uq_marketing_campaign_merchant_id"),
        UniqueConstraint(
            "merchant_id", "execution_key", name="uq_marketing_execution_key"
        ),
        ForeignKeyConstraint(
            ["merchant_id", "target_branch_id"],
            ["branches.merchant_id", "branches.id"],
            name="fk_marketing_campaign_branch",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["merchant_id", "reward_origin_id"],
            ["loyalty_transactions.merchant_id", "loyalty_transactions.id"],
            name="fk_marketing_reward_origin",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "(target_type = 'BY_BRANCH') = (target_branch_id IS NOT NULL)",
            name="ck_marketing_campaign_target",
        ),
        CheckConstraint(
            "btrim(title) <> '' AND btrim(message) <> '' AND length(message) <= 500",
            name="ck_marketing_campaign_content",
        ),
        CheckConstraint(
            "link ~ '^https://[^[:space:]]+$'", name="ck_marketing_campaign_link"
        ),
        CheckConstraint(_CAMPAIGN_STATE, name="ck_marketing_campaign_state"),
        CheckConstraint(DELIVERY_CHANNELS, name="ck_marketing_campaign_provider"),
        CheckConstraint(
            "(reward_origin_id IS NULL AND reward_floor IS NULL AND reward_ceiling IS NULL) OR "
            "(reward_origin_id IS NOT NULL AND reward_floor IS NOT NULL AND reward_ceiling IS NOT NULL "
            "AND reward_floor >= 0 AND reward_ceiling > reward_floor)",
            name="ck_marketing_reward_range",
        ),
        CheckConstraint(
            "jsonb_typeof(audience_filters) = 'object'",
            name="ck_marketing_audience_object",
        ),
        Index("ix_marketing_campaign_history", "merchant_id", "created_at", "id"),
        Index(
            "ix_marketing_campaign_quota",
            "merchant_id",
            "started_at",
            postgresql_where=text("started_at IS NOT NULL"),
        ),
        Index(
            "ix_marketing_campaign_due",
            text("coalesce(scheduled_at, updated_at)"),
            "id",
            postgresql_where=text("status = 'SCHEDULED'"),
        ),
        Index(
            "ix_marketing_campaign_sending",
            "id",
            postgresql_where=text("status = 'SENDING'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    merchant_id: Mapped[UUID] = mapped_column(
        ForeignKey("merchants.id", ondelete="RESTRICT")
    )
    created_by_user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT")
    )
    name: Mapped[str | None] = mapped_column(String(120))
    audience_filters: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    title: Mapped[str] = mapped_column(String(80))
    title_ar: Mapped[str | None] = mapped_column(String(80))
    title_en: Mapped[str | None] = mapped_column(String(80))
    message: Mapped[str] = mapped_column(Text)
    message_ar: Mapped[str | None] = mapped_column(Text)
    message_en: Mapped[str | None] = mapped_column(Text)
    link: Mapped[str | None] = mapped_column(String(500))
    target_type: Mapped[TargetType] = mapped_column(
        ENUM(TargetType, name="marketing_target_type")
    )
    target_branch_id: Mapped[UUID | None]
    birthday_occurrence: Mapped[date | None] = mapped_column(Date)
    reactivation: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    reward_origin_id: Mapped[UUID | None]
    reward_floor: Mapped[int | None] = mapped_column(BigInteger)
    reward_ceiling: Mapped[int | None] = mapped_column(BigInteger)
    delivery_provider: Mapped[DeliveryProvider] = mapped_column(
        String(6), server_default="GOOGLE"
    )
    status: Mapped[CampaignStatus] = mapped_column(
        ENUM(CampaignStatus, name="marketing_campaign_status"), server_default="DRAFT"
    )
    execution_key: Mapped[UUID | None]
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.statement_timestamp(),
    )

    @property
    def source(self) -> str:
        if self.reactivation:
            return "REACTIVATION"
        if self.birthday_occurrence is not None:
            return "BIRTHDAY"
        if self.reward_origin_id is not None:
            return "REWARD"
        return "MANUAL"


class CampaignRecipient(Base):
    __tablename__ = "marketing_campaign_recipients"
    __table_args__ = (
        ForeignKeyConstraint(
            ["merchant_id", "campaign_id"],
            ["marketing_campaigns.merchant_id", "marketing_campaigns.id"],
            name="fk_marketing_recipient_campaign",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["merchant_id", "customer_id"],
            ["customers.merchant_id", "customers.id"],
            name="fk_marketing_recipient_customer",
            ondelete="RESTRICT",
        ),
        CheckConstraint("attempt_count >= 0", name="ck_marketing_recipient_attempts"),
        CheckConstraint(
            "notification_language IN ('ar', 'en')",
            name="ck_marketing_recipient_language",
        ),
        CheckConstraint(
            "coalesce(google_status = 'ACCEPTED', false) = (accepted_at IS NOT NULL)",
            name="ck_marketing_recipient_acceptance",
        ),
        CheckConstraint(
            "google_status <> 'PROCESSING' OR (attempt_count > 0 AND next_attempt_at IS NOT NULL)",
            name="ck_marketing_recipient_claim",
        ),
        Index("ix_marketing_recipient_customer", "merchant_id", "customer_id"),
        Index(
            "ix_marketing_recipient_apple_pending",
            "campaign_id",
            "customer_id",
            postgresql_where=text("apple_status = 'PENDING'"),
        ),
        Index(
            "uq_marketing_recipient_birthday",
            "merchant_id",
            "customer_id",
            "birthday_occurrence",
            unique=True,
            postgresql_where=text("birthday_occurrence IS NOT NULL"),
        ),
        Index(
            "uq_marketing_recipient_reactivation",
            "merchant_id",
            "customer_id",
            "reactivation_cycle",
            unique=True,
            postgresql_where=text("reactivation_cycle IS NOT NULL"),
        ),
        Index(
            "ix_marketing_recipient_due",
            "next_attempt_at",
            "campaign_id",
            "customer_id",
            postgresql_where=text("google_status IN ('PENDING', 'PROCESSING')"),
        ),
    )

    campaign_id: Mapped[UUID] = mapped_column(primary_key=True)
    customer_id: Mapped[UUID] = mapped_column(primary_key=True)
    merchant_id: Mapped[UUID]
    birthday_occurrence: Mapped[date | None] = mapped_column(Date)
    reactivation_cycle: Mapped[UUID | None]
    google_status: Mapped[RecipientStatus | None] = mapped_column(
        ENUM(RecipientStatus, name="marketing_recipient_status")
    )
    apple_status: Mapped[RecipientStatus | None] = mapped_column(
        ENUM(RecipientStatus, name="marketing_recipient_status")
    )
    apple_pass_tag: Mapped[int | None] = mapped_column(BigInteger)
    apple_skip_reason: Mapped[str | None] = mapped_column(String(64))
    notification_language: Mapped[str | None] = mapped_column(String(2))
    apple_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_count: Mapped[int] = mapped_column(server_default=text("0"))
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.statement_timestamp(),
    )


class BirthdaySchedule(Base):
    __tablename__ = "marketing_birthday_schedules"
    __table_args__ = (
        CheckConstraint(
            "days_before BETWEEN 0 AND 366", name="ck_birthday_days_before"
        ),
        CheckConstraint(DELIVERY_CHANNELS, name="ck_marketing_birthday_provider"),
        Index(
            "ix_birthday_schedule_due",
            "next_run_at",
            "merchant_id",
            postgresql_where=text("enabled"),
        ),
    )

    merchant_id: Mapped[UUID] = mapped_column(
        ForeignKey("merchants.id", ondelete="RESTRICT"), primary_key=True
    )
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    enabled: Mapped[bool]
    days_before: Mapped[int]
    local_time: Mapped[time] = mapped_column(Time)
    title_ar: Mapped[str | None] = mapped_column(String(80))
    title_en: Mapped[str | None] = mapped_column(String(80))
    message_ar: Mapped[str] = mapped_column(Text)
    message_en: Mapped[str] = mapped_column(Text)
    delivery_provider: Mapped[DeliveryProvider] = mapped_column(
        String(6), server_default="GOOGLE"
    )
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ReactivationSchedule(Base):
    __tablename__ = "marketing_reactivation_schedules"
    __table_args__ = (
        CheckConstraint(
            "inactivity_days BETWEEN 1 AND 366", name="ck_reactivation_inactivity_days"
        ),
        CheckConstraint(DELIVERY_CHANNELS, name="ck_marketing_reactivation_provider"),
        Index(
            "ix_reactivation_schedule_due",
            "next_run_at",
            "merchant_id",
            postgresql_where=text("enabled"),
        ),
    )

    merchant_id: Mapped[UUID] = mapped_column(
        ForeignKey("merchants.id", ondelete="RESTRICT"), primary_key=True
    )
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    inactivity_days: Mapped[int] = mapped_column(server_default=text("20"))
    local_time: Mapped[time] = mapped_column(Time)
    title_ar: Mapped[str | None] = mapped_column(String(80))
    title_en: Mapped[str | None] = mapped_column(String(80))
    message_ar: Mapped[str] = mapped_column(Text)
    message_en: Mapped[str] = mapped_column(Text)
    delivery_provider: Mapped[DeliveryProvider] = mapped_column(
        String(6), server_default="GOOGLE"
    )
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

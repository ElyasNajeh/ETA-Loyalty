from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Text,
)
from sqlalchemy import UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import ENUM, JSONB, ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.database import Base


class Plan(StrEnum):
    TRIAL = "TRIAL"
    SEMI_ANNUAL = "SEMI_ANNUAL"
    ANNUAL = "ANNUAL"


class SubscriptionStatus(StrEnum):
    INACTIVE = "INACTIVE"
    TRIAL = "TRIAL"
    ACTIVE = "ACTIVE"
    EXPIRED = "EXPIRED"


class PaymentType(StrEnum):
    NEW_SUBSCRIPTION = "NEW_SUBSCRIPTION"
    RENEWAL = "RENEWAL"
    BRANCH_UPGRADE = "BRANCH_UPGRADE"


class PaymentMethod(StrEnum):
    CASH = "CASH"
    BANK_TRANSFER = "BANK_TRANSFER"


class SubscriptionSettings(Base):
    __tablename__ = "subscription_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_subscription_settings_singleton"),
        CheckConstraint(
            "annual_base_price BETWEEN 0.01 AND 9999999999.99 AND semiannual_base_price BETWEEN 0.01 AND 9999999999.99 "
            "AND annual_extra_branch_price BETWEEN 0.01 AND 9999999999.99 "
            "AND semiannual_extra_branch_price BETWEEN 0.01 AND 9999999999.99",
            name="ck_subscription_settings_prices",
        ),
        CheckConstraint(
            "auto_pricing_max_branches > 0 AND default_trial_days BETWEEN 1 AND 365",
            name="ck_subscription_settings_limits",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    annual_base_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    semiannual_base_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    annual_extra_branch_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    semiannual_extra_branch_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    auto_pricing_max_branches: Mapped[int]
    default_trial_days: Mapped[int]
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.clock_timestamp(),
        onupdate=func.clock_timestamp(),
    )


class Subscription(Base):
    __tablename__ = "subscriptions"
    __table_args__ = (
        UniqueConstraint("merchant_id", "id", name="uq_subscriptions_merchant_id"),
        UniqueConstraint(
            "id", "starts_at", "expires_at", name="uq_subscriptions_allocation_dates"
        ),
        CheckConstraint(
            "isfinite(starts_at) AND isfinite(expires_at) AND starts_at < expires_at AND branch_count > 0",
            name="ck_subscriptions_dates_branches",
        ),
        CheckConstraint(
            "(subscription_type = 'TRIAL' AND final_price = 0 AND original_price IS NOT DISTINCT FROM 0) OR "
            "(subscription_type <> 'TRIAL' AND final_price BETWEEN 0.01 AND 9999999999.99 "
            "AND (original_price IS NULL OR original_price BETWEEN 0.01 AND 9999999999.99))",
            name="ck_subscriptions_prices",
        ),
        CheckConstraint(
            "jsonb_typeof(pricing_snapshot) = 'object'",
            name="ck_subscriptions_price_snapshot",
        ),
        Index("ix_subscriptions_merchant_start", "merchant_id", "starts_at", "id"),
        Index(
            "ix_subscriptions_due",
            "expires_at",
            "id",
            postgresql_where=text("expiration_processed_at IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    merchant_id: Mapped[UUID] = mapped_column(
        ForeignKey("merchants.id", ondelete="RESTRICT")
    )
    subscription_type: Mapped[Plan] = mapped_column(
        ENUM(Plan, name="subscription_plan")
    )
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    branch_count: Mapped[int]
    original_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    final_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    pricing_snapshot: Mapped[dict] = mapped_column(JSONB)
    created_by: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.clock_timestamp(),
        onupdate=func.clock_timestamp(),
    )
    expiration_processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )


class CoveredBranch(Base):
    __tablename__ = "subscription_branches"
    __table_args__ = (
        ForeignKeyConstraint(
            ["merchant_id", "subscription_id"],
            ["subscriptions.merchant_id", "subscriptions.id"],
            name="fk_subscription_branches_period",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["merchant_id", "branch_id"],
            ["branches.merchant_id", "branches.id"],
            name="fk_subscription_branches_branch",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["subscription_id", "starts_at", "expires_at"],
            ["subscriptions.id", "subscriptions.starts_at", "subscriptions.expires_at"],
            name="fk_subscription_branches_dates",
            onupdate="CASCADE",
        ),
        ExcludeConstraint(
            ("branch_id", "="),
            (text("tstzrange(starts_at, expires_at, '[)')"), "&&"),
            name="ex_subscription_branches_period",
            using="gist",
        ),
        Index(
            "ix_subscription_branches_branch_start",
            "branch_id",
            "starts_at",
            "subscription_id",
        ),
    )

    subscription_id: Mapped[UUID] = mapped_column(primary_key=True)
    branch_id: Mapped[UUID] = mapped_column(primary_key=True)
    merchant_id: Mapped[UUID]
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PaymentBatch(Base):
    __tablename__ = "subscription_payment_batches"
    __table_args__ = (
        UniqueConstraint("merchant_id", "id", name="uq_subscription_batches_scope"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    merchant_id: Mapped[UUID] = mapped_column(
        ForeignKey("merchants.id", ondelete="RESTRICT")
    )
    recorded_by: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT")
    )
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class Payment(Base):
    __tablename__ = "subscription_payments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["merchant_id", "subscription_id"],
            ["subscriptions.merchant_id", "subscriptions.id"],
            name="fk_subscription_payments_period",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["merchant_id", "batch_id"],
            [
                "subscription_payment_batches.merchant_id",
                "subscription_payment_batches.id",
            ],
            name="fk_subscription_payments_batch",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "batch_id IS NULL OR (branch_id IS NOT NULL AND payment_type <> 'BRANCH_UPGRADE')",
            name="ck_subscription_payments_batch_allocation",
        ),
        ForeignKeyConstraint(
            ["subscription_id", "branch_id"],
            [
                "subscription_branches.subscription_id",
                "subscription_branches.branch_id",
            ],
            name="fk_subscription_payments_coverage",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "payment_type <> 'BRANCH_UPGRADE' OR branch_id IS NOT NULL",
            name="ck_subscription_payments_branch",
        ),
        CheckConstraint(
            "(amount BETWEEN 0.01 AND 9999999999.99 OR (amount = 0 AND payment_type = 'BRANCH_UPGRADE' "
            "AND original_amount IS NOT DISTINCT FROM 0)) "
            "AND (original_amount IS NULL OR original_amount BETWEEN 0 AND 9999999999.99) AND isfinite(paid_at)",
            name="ck_subscription_payments_amount",
        ),
        CheckConstraint(
            "jsonb_typeof(pricing_snapshot) = 'object'",
            name="ck_subscription_payments_price_snapshot",
        ),
        Index(
            "uq_subscription_payments_period",
            "subscription_id",
            unique=True,
            postgresql_where=text("payment_type <> 'BRANCH_UPGRADE'"),
        ),
        Index(
            "uq_subscription_payments_upgrade",
            "subscription_id",
            "branch_id",
            unique=True,
            postgresql_where=text("payment_type = 'BRANCH_UPGRADE'"),
        ),
        Index("ix_subscription_payments_merchant_date", "merchant_id", "paid_at", "id"),
        Index("ix_subscription_payments_date", "paid_at", "id"),
        Index(
            "uq_subscription_payment_batch_branch",
            "batch_id",
            "branch_id",
            unique=True,
            postgresql_where=text("batch_id IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    merchant_id: Mapped[UUID]
    subscription_id: Mapped[UUID]
    branch_id: Mapped[UUID | None]
    batch_id: Mapped[UUID | None]
    payment_type: Mapped[PaymentType] = mapped_column(
        ENUM(PaymentType, name="subscription_payment_type")
    )
    payment_method: Mapped[PaymentMethod] = mapped_column(
        ENUM(PaymentMethod, name="subscription_payment_method")
    )
    original_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    paid_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)
    recorded_by: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    idempotency_key: Mapped[UUID] = mapped_column(unique=True)
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    pricing_snapshot: Mapped[dict] = mapped_column(JSONB)

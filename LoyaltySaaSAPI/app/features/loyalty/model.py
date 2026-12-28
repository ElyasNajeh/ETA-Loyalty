from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import ENUM, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.database import Base
from app.shared.bilingual import translation_constraint


class ProgramType(StrEnum):
    POINTS = "POINTS"
    STAMPS = "STAMPS"


program_type_column = ENUM(ProgramType, name="loyalty_program_type")


class EarningMode(StrEnum):
    PURCHASE_BASED = "PURCHASE_BASED"
    VISIT_BASED = "VISIT_BASED"
    MANUAL = "MANUAL"
    QUANTITY_BASED = "QUANTITY_BASED"


class RoundingMode(StrEnum):
    FLOOR = "FLOOR"
    ROUND = "ROUND"
    CEIL = "CEIL"


class TransactionType(StrEnum):
    EARN = "EARN"
    REDEEM = "REDEEM"
    REVERSAL = "REVERSAL"


class LoyaltySettings(Base):
    __tablename__ = "loyalty_settings"
    __table_args__ = (
        CheckConstraint(
            "purchase_amount_per_rule > 0 AND purchase_amount_per_rule <> 'NaN'",
            name="ck_loyalty_settings_rule_amount",
        ),
        CheckConstraint(
            "minimum_purchase_amount >= 0 AND minimum_purchase_amount <> 'NaN'",
            name="ck_loyalty_settings_minimum",
        ),
        CheckConstraint(
            "points_per_rule > 0 AND maximum_points_per_transaction > 0",
            name="ck_loyalty_settings_points",
        ),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_loyalty_settings_currency"),
        CheckConstraint("version > 0", name="ck_loyalty_settings_version"),
    )

    merchant_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "merchants.id", name="fk_loyalty_settings_merchant", ondelete="RESTRICT"
        ),
        primary_key=True,
    )
    program_type: Mapped[ProgramType] = mapped_column(
        program_type_column, server_default="POINTS"
    )
    saved_earning_rules: Mapped[dict[str, dict]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )
    earning_mode: Mapped[EarningMode] = mapped_column(
        ENUM(EarningMode, name="loyalty_earning_mode"),
        server_default="PURCHASE_BASED",
    )
    purchase_amount_per_rule: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), server_default=text("10")
    )
    points_per_rule: Mapped[int] = mapped_column(server_default=text("1"))
    rounding_mode: Mapped[RoundingMode] = mapped_column(
        ENUM(RoundingMode, name="loyalty_rounding_mode"),
        server_default="FLOOR",
    )
    currency: Mapped[str] = mapped_column(String(3), server_default="ILS")
    minimum_purchase_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), server_default=text("0")
    )
    maximum_points_per_transaction: Mapped[int | None]
    allow_cross_branch_redemption: Mapped[bool] = mapped_column(server_default=true())
    version: Mapped[int] = mapped_column(server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.statement_timestamp(),
    )


class LoyaltyTransaction(Base):
    __tablename__ = "loyalty_transactions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["merchant_id", "branch_id"],
            ["branches.merchant_id", "branches.id"],
            name="fk_loyalty_transactions_branch",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["merchant_id", "customer_id"],
            ["customers.merchant_id", "customers.id"],
            name="fk_loyalty_transactions_customer",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["merchant_id", "reward_id"],
            ["rewards.merchant_id", "rewards.id"],
            name="fk_loyalty_transactions_reward",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["merchant_id", "customer_id", "reversed_transaction_id"],
            [
                "loyalty_transactions.merchant_id",
                "loyalty_transactions.customer_id",
                "loyalty_transactions.id",
            ],
            name="fk_loyalty_transactions_original",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "merchant_id",
            "customer_id",
            "id",
            name="uq_loyalty_transactions_merchant_customer_id",
        ),
        UniqueConstraint(
            "merchant_id", "id", name="uq_loyalty_transactions_merchant_id_id"
        ),
        UniqueConstraint(
            "merchant_id", "idempotency_key", name="uq_loyalty_transactions_idempotency"
        ),
        UniqueConstraint(
            "reversed_transaction_id", name="uq_loyalty_transactions_reversal"
        ),
        CheckConstraint(
            "balance_before >= 0 AND balance_after >= 0 AND balance_after - balance_before = points_delta",
            name="ck_loyalty_transactions_balance",
        ),
        CheckConstraint(
            "purchase_amount >= 0 AND purchase_amount <> 'NaN'",
            name="ck_loyalty_transactions_amount",
        ),
        CheckConstraint(
            "purchase_quantity IS NULL OR (purchase_quantity > 0 AND transaction_type = 'EARN' "
            "AND settings_snapshot->>'earning_mode' IS NOT DISTINCT FROM 'QUANTITY_BASED')",
            name="ck_loyalty_transactions_quantity",
        ),
        CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name="ck_loyalty_transactions_currency"
        ),
        CheckConstraint(
            "jsonb_typeof(settings_snapshot) = 'object'",
            name="ck_loyalty_transactions_snapshot",
        ),
        CheckConstraint(
            "request_hash ~ '^[0-9a-f]{64}$'",
            name="ck_loyalty_transactions_request_hash",
        ),
        CheckConstraint(
            "(reward_id IS NULL AND reward_snapshot IS NULL) OR "
            "(reward_id IS NOT NULL AND reward_snapshot IS NOT NULL AND jsonb_typeof(reward_snapshot) = 'object')",
            name="ck_loyalty_transactions_reward_snapshot",
        ),
        CheckConstraint(
            "(transaction_type = 'EARN' AND points_delta >= 0 AND reward_id IS NULL AND reversed_transaction_id IS NULL "
            "AND reversal_reason IS NULL) OR (transaction_type = 'REDEEM' AND points_delta < 0 AND reward_id IS NOT NULL "
            "AND purchase_amount IS NULL AND reversed_transaction_id IS NULL AND reversal_reason IS NULL) "
            "OR (transaction_type = 'REVERSAL' "
            "AND reversed_transaction_id IS NOT NULL AND reversal_reason IS NOT NULL "
            "AND reversal_reason ~ '[^[:space:]]' AND char_length(reversal_reason) <= 500)",
            name="ck_loyalty_transactions_type",
        ),
        Index(
            "ix_loyalty_transactions_merchant_created",
            "merchant_id",
            "created_at",
            "id",
        ),
        Index(
            "ix_loyalty_transactions_customer_created",
            "merchant_id",
            "customer_id",
            "created_at",
            "id",
        ),
        Index(
            "ix_loyalty_transactions_branch_created",
            "merchant_id",
            "branch_id",
            "created_at",
            "id",
        ),
        Index(
            "ix_loyalty_transactions_type_created",
            "merchant_id",
            "transaction_type",
            "created_at",
            "id",
        ),
        Index("ix_loyalty_transactions_reporting_date", "created_at"),
        Index(
            "ix_loyalty_transactions_merchant_actor_date",
            "merchant_id",
            "actor_user_id",
            "created_at",
        ),
        Index(
            "ix_loyalty_transactions_reward",
            "merchant_id",
            "reward_id",
            postgresql_where=text("reward_id IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    merchant_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "merchants.id", name="fk_loyalty_transactions_merchant", ondelete="RESTRICT"
        ),
    )
    branch_id: Mapped[UUID]
    customer_id: Mapped[UUID]
    actor_user_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "users.id", name="fk_loyalty_transactions_actor", ondelete="RESTRICT"
        ),
    )
    transaction_type: Mapped[TransactionType] = mapped_column(
        ENUM(TransactionType, name="loyalty_transaction_type")
    )
    purchase_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    purchase_quantity: Mapped[int | None]
    currency: Mapped[str] = mapped_column(String(3))
    program_type: Mapped[ProgramType] = mapped_column(
        program_type_column, server_default="POINTS"
    )
    product_snapshot: Mapped[list[dict] | None] = mapped_column(
        JSONB(none_as_null=True)
    )
    points_delta: Mapped[int] = mapped_column(BigInteger)
    balance_before: Mapped[int] = mapped_column(BigInteger)
    balance_after: Mapped[int] = mapped_column(BigInteger)
    settings_snapshot: Mapped[dict] = mapped_column(JSONB)
    reward_id: Mapped[UUID | None]
    reward_snapshot: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    reversed_transaction_id: Mapped[UUID | None]
    reversal_reason: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[UUID]
    request_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.statement_timestamp()
    )


class CustomerBranchBalance(Base):
    __tablename__ = "customer_branch_balances"
    __table_args__ = (
        ForeignKeyConstraint(
            ["merchant_id", "customer_id"],
            ["customers.merchant_id", "customers.id"],
            name="fk_customer_branch_balances_customer",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["merchant_id", "branch_id"],
            ["branches.merchant_id", "branches.id"],
            name="fk_customer_branch_balances_branch",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "points_balance >= 0", name="ck_customer_branch_balances_points"
        ),
    )

    merchant_id: Mapped[UUID]
    customer_id: Mapped[UUID] = mapped_column(primary_key=True)
    branch_id: Mapped[UUID] = mapped_column(primary_key=True)
    points_balance: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.statement_timestamp()
    )


class LoyaltyTransactionAllocation(Base):
    __tablename__ = "loyalty_transaction_allocations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["merchant_id", "transaction_id"],
            ["loyalty_transactions.merchant_id", "loyalty_transactions.id"],
            name="fk_loyalty_allocations_transaction",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["merchant_id", "branch_id"],
            ["branches.merchant_id", "branches.id"],
            name="fk_loyalty_allocations_branch",
            ondelete="RESTRICT",
        ),
    )

    merchant_id: Mapped[UUID]
    transaction_id: Mapped[UUID] = mapped_column(primary_key=True)
    branch_id: Mapped[UUID] = mapped_column(primary_key=True)
    points_delta: Mapped[int] = mapped_column(BigInteger)


class EligibleProduct(Base):
    __tablename__ = "loyalty_products"
    __table_args__ = (
        ForeignKeyConstraint(
            ["merchant_id", "branch_id"],
            ["branches.merchant_id", "branches.id"],
            name="fk_loyalty_products_branch",
            ondelete="RESTRICT",
        ),
        translation_constraint("loyalty_products", "name", 120),
        Index("ix_loyalty_products_merchant", "merchant_id", "branch_id", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    merchant_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "merchants.id", name="fk_loyalty_products_merchant", ondelete="RESTRICT"
        ),
    )
    branch_id: Mapped[UUID | None]
    name: Mapped[str] = mapped_column(String(120))
    name_ar: Mapped[str] = mapped_column(String(120))
    name_en: Mapped[str] = mapped_column(String(120))
    is_active: Mapped[bool] = mapped_column(server_default=true())

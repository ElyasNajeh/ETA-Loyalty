from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
)
from sqlalchemy import UniqueConstraint
from sqlalchemy import func, text, true
from sqlalchemy.orm import Mapped, mapped_column

from app.db.database import Base


class Customer(Base):
    __tablename__ = "customers"
    __table_args__ = (
        UniqueConstraint("merchant_id", "phone", name="uq_customers_merchant_phone"),
        UniqueConstraint("merchant_id", "id", name="uq_customers_merchant_id_id"),
        UniqueConstraint("loyalty_code", name="uq_customers_loyalty_code"),
        ForeignKeyConstraint(
            ["merchant_id", "registration_branch_id"],
            ["branches.merchant_id", "branches.id"],
            name="fk_customers_registration_branch",
            ondelete="RESTRICT",
        ),
        CheckConstraint("btrim(full_name) <> ''", name="ck_customers_name"),
        CheckConstraint("phone ~ '^[+][1-9][0-9]{1,14}$'", name="ck_customers_phone"),
        CheckConstraint(
            "date_of_birth <= (created_at AT TIME ZONE 'Asia/Hebron')::date",
            name="ck_customers_birth_date",
        ),
        CheckConstraint("points_balance >= 0", name="ck_customers_points_balance"),
        CheckConstraint(
            "loyalty_code ~ '^[0-9a-f]{32}$'", name="ck_customers_loyalty_code"
        ),
        Index("ix_customers_merchant_created", "merchant_id", "created_at", "id"),
        Index(
            "ix_customers_merchant_branch_created",
            "merchant_id",
            "registration_branch_id",
            "created_at",
            "id",
        ),
        Index(
            "ix_customers_merchant_status_created",
            "merchant_id",
            "is_active",
            "created_at",
            "id",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    merchant_id: Mapped[UUID] = mapped_column(
        ForeignKey("merchants.id", name="fk_customers_merchant", ondelete="RESTRICT"),
    )
    registration_branch_id: Mapped[UUID]
    full_name: Mapped[str] = mapped_column(String(200))
    phone: Mapped[str] = mapped_column(String(16))
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    proximity_notifications_enabled: Mapped[bool] = mapped_column(server_default=true())
    points_balance: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    loyalty_code: Mapped[str] = mapped_column(
        String(32), server_default=text("replace(gen_random_uuid()::text, '-', '')")
    )
    is_active: Mapped[bool] = mapped_column(server_default=true())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.statement_timestamp(),
    )


class CustomerMarketingConsent(Base):
    __tablename__ = "customer_marketing_consent"
    __table_args__ = (
        ForeignKeyConstraint(
            ["merchant_id", "customer_id"],
            ["customers.merchant_id", "customers.id"],
            name="fk_customer_marketing_consent_scope",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "language IN ('ar', 'en')", name="ck_customer_marketing_consent_language"
        ),
        CheckConstraint(
            "withdrawn_at IS NULL OR (granted AND withdrawn_at >= recorded_at)",
            name="ck_customer_marketing_consent_withdrawal",
        ),
    )

    merchant_id: Mapped[UUID] = mapped_column(primary_key=True)
    customer_id: Mapped[UUID] = mapped_column(primary_key=True)
    granted: Mapped[bool]
    language: Mapped[str] = mapped_column(String(2))
    terms_version: Mapped[str] = mapped_column(String(32))
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CustomerRecoveryToken(Base):
    __tablename__ = "customer_recovery_tokens"
    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="ck_customer_recovery_expiry"),
        CheckConstraint(
            "used_at IS NULL OR revoked_at IS NULL",
            name="ck_customer_recovery_terminal_state",
        ),
        Index(
            "uq_customer_recovery_outstanding",
            "customer_id",
            unique=True,
            postgresql_where=text("used_at IS NULL AND revoked_at IS NULL"),
        ),
        Index("ix_customer_recovery_history", "customer_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    customer_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "customers.id", name="fk_customer_recovery_customer", ondelete="RESTRICT"
        ),
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    issued_by: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", name="fk_customer_recovery_issuer", ondelete="RESTRICT"),
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

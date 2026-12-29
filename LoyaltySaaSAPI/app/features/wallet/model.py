from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
)
from sqlalchemy import UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import ENUM, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.database import Base
from app.shared.bilingual import translation_constraint

ACTIVE_JOBS = "status IN ('PENDING', 'PROCESSING')"


BRANCH_LOGOS = "branch-wallet-logos"
BRANCH_STRIPS = "branch-wallet-strips"
BRANCH_STAMPS = "branch-wallet-stamps"


class CardDesign(Base):
    __tablename__ = "card_designs"
    __table_args__ = (
        translation_constraint("card_designs", "card_title", 80),
        CheckConstraint("card_title ~ '[^[:space:]]'", name="ck_card_designs_title"),
        CheckConstraint(
            "background_color ~ '^#[0-9A-Fa-f]{6}$' AND foreground_color ~ '^#[0-9A-Fa-f]{6}$' "
            "AND label_color ~ '^#[0-9A-Fa-f]{6}$'",
            name="ck_card_designs_colors",
        ),
        CheckConstraint(
            "strip_image_path ~ '^[0-9a-f]{32}[.]png$'", name="ck_card_designs_strip"
        ),
    )

    merchant_id: Mapped[UUID] = mapped_column(
        ForeignKey("merchants.id", ondelete="RESTRICT"), primary_key=True
    )
    card_title: Mapped[str] = mapped_column(String(80))
    card_title_ar: Mapped[str | None] = mapped_column(String(80))
    card_title_en: Mapped[str | None] = mapped_column(String(80))
    background_color: Mapped[str] = mapped_column(String(7), server_default="#172033")
    foreground_color: Mapped[str] = mapped_column(String(7), server_default="#FFFFFF")
    label_color: Mapped[str] = mapped_column(String(7), server_default="#D0DBF0")
    strip_image_path: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.statement_timestamp(),
    )


class BranchCardDesign(Base):
    __tablename__ = "branch_card_designs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["merchant_id", "branch_id"],
            ["branches.merchant_id", "branches.id"],
            name="fk_branch_card_design_branch",
            ondelete="RESTRICT",
        ),
        translation_constraint("branch_card_designs", "card_title", 80),
        CheckConstraint(
            "card_title ~ '[^[:space:]]'", name="ck_branch_card_design_title"
        ),
        CheckConstraint(
            "background_color ~ '^#[0-9A-Fa-f]{6}$' AND foreground_color ~ '^#[0-9A-Fa-f]{6}$' "
            "AND label_color ~ '^#[0-9A-Fa-f]{6}$'",
            name="ck_branch_card_design_colors",
        ),
        CheckConstraint(
            "logo_path ~ '^[0-9a-f]{32}[.]png$' AND strip_image_path ~ '^[0-9a-f]{32}[.]png$'",
            name="ck_branch_card_design_assets",
        ),
        CheckConstraint(
            "stamp_image_path ~ '^[0-9a-f]{32}[.]png$'",
            name="ck_branch_card_stamp_asset",
        ),
        Index("ix_branch_card_design_merchant", "merchant_id", "branch_id"),
    )

    branch_id: Mapped[UUID] = mapped_column(primary_key=True)
    merchant_id: Mapped[UUID]
    card_title: Mapped[str] = mapped_column(String(80))
    card_title_ar: Mapped[str | None] = mapped_column(String(80))
    card_title_en: Mapped[str | None] = mapped_column(String(80))
    background_color: Mapped[str] = mapped_column(String(7))
    foreground_color: Mapped[str] = mapped_column(String(7))
    label_color: Mapped[str] = mapped_column(String(7))
    stamp_style: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    notification_title: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    stamp_image_path: Mapped[str | None] = mapped_column(String(36))
    logo_path: Mapped[str | None] = mapped_column(String(36))
    strip_image_path: Mapped[str | None] = mapped_column(String(36))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.statement_timestamp(),
    )


class WalletPass(Base):
    __tablename__ = "apple_wallet_passes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["merchant_id", "customer_id"],
            ["customers.merchant_id", "customers.id"],
            ondelete="RESTRICT",
            name="fk_wallet_passes_customer",
        ),
        UniqueConstraint(
            "merchant_id", "customer_id", name="uq_wallet_passes_customer"
        ),
        UniqueConstraint("merchant_id", "id", name="uq_wallet_passes_merchant_id"),
        CheckConstraint(
            "serial_number ~ '^[0-9a-f]{32}$'", name="ck_wallet_passes_serial"
        ),
        CheckConstraint("update_tag > 0", name="ck_wallet_passes_tag"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    merchant_id: Mapped[UUID]
    customer_id: Mapped[UUID]
    serial_number: Mapped[str] = mapped_column(String(32), unique=True)
    authentication_token: Mapped[str] = mapped_column(String(256))
    update_tag: Mapped[int] = mapped_column(
        BigInteger, server_default=text("wallet_next_update_tag()")
    )
    http_revision_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("date_trunc('second', clock_timestamp())"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class WalletDevice(Base):
    __tablename__ = "apple_wallet_devices"
    __table_args__ = (
        CheckConstraint(
            "char_length(device_library_identifier) >= 1",
            name="ck_wallet_devices_library_identifier",
        ),
        CheckConstraint(
            "push_token ~ '^[0-9a-f]+$' AND length(push_token) BETWEEN 2 AND 256 AND mod(length(push_token), 2) = 0",
            name="ck_wallet_devices_push_token",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    device_library_identifier: Mapped[str] = mapped_column(String(128), unique=True)
    push_token: Mapped[str] = mapped_column(String(256))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class WalletRegistration(Base):
    __tablename__ = "apple_wallet_registrations"
    __table_args__ = (Index("ix_wallet_registrations_pass", "pass_id", "device_id"),)

    device_id: Mapped[UUID] = mapped_column(
        ForeignKey("apple_wallet_devices.id", ondelete="CASCADE"), primary_key=True
    )
    pass_id: Mapped[UUID] = mapped_column(
        ForeignKey("apple_wallet_passes.id", ondelete="RESTRICT"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class JobStatus(StrEnum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class GoogleClass(Base):
    __tablename__ = "google_wallet_classes"
    __table_args__ = (
        UniqueConstraint("merchant_id", "id", name="uq_google_classes_merchant_id"),
        UniqueConstraint(
            "merchant_id",
            "branch_id",
            name="uq_google_classes_scope",
            postgresql_nulls_not_distinct=True,
        ),
        ForeignKeyConstraint(
            ["merchant_id", "branch_id"],
            ["branches.merchant_id", "branches.id"],
            name="fk_google_classes_branch",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "class_id ~ '^[0-9]+[.]class-[0-9a-f]{32}$'", name="ck_google_class_id"
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    merchant_id: Mapped[UUID] = mapped_column(
        ForeignKey("merchants.id", ondelete="RESTRICT")
    )
    branch_id: Mapped[UUID | None]
    class_id: Mapped[str] = mapped_column(String(80), unique=True)
    update_tag: Mapped[int] = mapped_column(BigInteger, server_default=text("1"))
    synced_tag: Mapped[int | None] = mapped_column(BigInteger)
    review_status: Mapped[str | None] = mapped_column(String(24))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class GoogleObject(Base):
    __tablename__ = "google_wallet_objects"
    __table_args__ = (
        UniqueConstraint("merchant_id", "id", name="uq_google_objects_merchant_id"),
        UniqueConstraint(
            "merchant_id", "customer_id", name="uq_google_objects_customer"
        ),
        ForeignKeyConstraint(
            ["merchant_id", "customer_id"],
            ["customers.merchant_id", "customers.id"],
            name="fk_google_objects_customer",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["merchant_id", "class_ref"],
            ["google_wallet_classes.merchant_id", "google_wallet_classes.id"],
            name="fk_google_objects_class",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "object_id ~ '^[0-9]+[.]object-[0-9a-f]{32}$'", name="ck_google_object_id"
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    merchant_id: Mapped[UUID]
    class_ref: Mapped[UUID]
    customer_id: Mapped[UUID]
    object_id: Mapped[str] = mapped_column(String(80), unique=True)
    update_tag: Mapped[int] = mapped_column(BigInteger, server_default=text("1"))
    synced_tag: Mapped[int | None] = mapped_column(BigInteger)
    has_users: Mapped[bool | None]
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class WalletJob(Base):
    __tablename__ = "wallet_update_jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["merchant_id", "pass_id"],
            ["apple_wallet_passes.merchant_id", "apple_wallet_passes.id"],
            ondelete="RESTRICT",
            name="fk_wallet_jobs_pass",
        ),
        ForeignKeyConstraint(
            ["merchant_id", "google_class_id"],
            ["google_wallet_classes.merchant_id", "google_wallet_classes.id"],
            ondelete="RESTRICT",
            name="fk_wallet_jobs_google_class",
        ),
        ForeignKeyConstraint(
            ["merchant_id", "google_object_id"],
            ["google_wallet_objects.merchant_id", "google_wallet_objects.id"],
            ondelete="RESTRICT",
            name="fk_wallet_jobs_google_object",
        ),
        CheckConstraint(
            "num_nonnulls(pass_id, google_class_id, google_object_id) = 1",
            name="ck_wallet_jobs_target",
        ),
        CheckConstraint("attempts >= 0", name="ck_wallet_jobs_attempts"),
        CheckConstraint(
            "(status = 'PROCESSING' AND claimed_tag IS NOT NULL AND attempts > 0) OR status <> 'PROCESSING'",
            name="ck_wallet_jobs_claim",
        ),
        Index(
            "uq_wallet_jobs_active_pass",
            "pass_id",
            unique=True,
            postgresql_where=text(ACTIVE_JOBS),
        ),
        Index(
            "ix_wallet_jobs_due",
            "next_attempt_at",
            "id",
            postgresql_where=text(ACTIVE_JOBS + " AND pass_id IS NOT NULL"),
        ),
        Index(
            "ix_wallet_jobs_due_google",
            "next_attempt_at",
            "id",
            postgresql_where=text(ACTIVE_JOBS + " AND pass_id IS NULL"),
        ),
        Index("ix_wallet_jobs_pass", "pass_id", "merchant_id"),
        Index(
            "uq_wallet_jobs_active_google_class",
            "google_class_id",
            unique=True,
            postgresql_where=text(ACTIVE_JOBS + " AND google_class_id IS NOT NULL"),
        ),
        Index(
            "uq_wallet_jobs_active_google_object",
            "google_object_id",
            unique=True,
            postgresql_where=text(ACTIVE_JOBS + " AND google_object_id IS NOT NULL"),
        ),
        Index(
            "ix_wallet_jobs_google_class",
            "google_class_id",
            "merchant_id",
            postgresql_where=text("google_class_id IS NOT NULL"),
        ),
        Index(
            "ix_wallet_jobs_google_object",
            "google_object_id",
            "merchant_id",
            postgresql_where=text("google_object_id IS NOT NULL"),
        ),
        Index(
            "ix_wallet_jobs_retention",
            "updated_at",
            "id",
            postgresql_where=text("status IN ('COMPLETED', 'FAILED')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    merchant_id: Mapped[UUID]
    pass_id: Mapped[UUID | None]
    google_class_id: Mapped[UUID | None]
    google_object_id: Mapped[UUID | None]
    status: Mapped[JobStatus] = mapped_column(
        ENUM(JobStatus, name="wallet_job_status"), server_default="PENDING"
    )
    attempts: Mapped[int] = mapped_column(server_default=text("0"))
    claimed_tag: Mapped[int | None] = mapped_column(BigInteger)
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import DOUBLE_PRECISION, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.database import Base
from app.shared.bilingual import translation_constraint


class Branch(Base):
    __tablename__ = "branches"
    __table_args__ = (
        translation_constraint("branches", "name", 200),
        translation_constraint("branches", "address", 2000),
        translation_constraint("branches", "proximity_message", 1000),
        UniqueConstraint("merchant_id", "id", name="uq_branches_merchant_id_id"),
        CheckConstraint(
            "registration_code ~ '^[0-9a-f]{32}$'", name="ck_branches_registration_code"
        ),
        CheckConstraint(
            "btrim(name) <> '' AND btrim(address) <> ''",
            name="ck_branches_required_text",
        ),
        CheckConstraint(
            "jsonb_typeof(approach_locations) = 'array' AND jsonb_array_length(approach_locations) <= 9",
            name="ck_branch_approach_count",
        ),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="ck_branches_latitude"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="ck_branches_longitude"),
        CheckConstraint("proximity_radius > 0", name="ck_branches_positive_radius"),
        CheckConstraint(
            "NOT proximity_enabled OR (latitude IS NOT NULL AND longitude IS NOT NULL)",
            name="ck_branches_proximity_complete",
        ),
        CheckConstraint(
            "jsonb_typeof(working_hours) = 'object'",
            name="ck_branches_working_hours_object",
        ),
        Index(
            "ix_branches_merchant_status_created",
            "merchant_id",
            "is_active",
            "created_at",
            "id",
        ),
        Index(
            "ix_branches_wallet_locations",
            "merchant_id",
            "created_at",
            "id",
            postgresql_where=text("is_active AND proximity_enabled"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    merchant_id: Mapped[UUID] = mapped_column(
        ForeignKey("merchants.id", name="fk_branches_merchant", ondelete="RESTRICT"),
    )
    name: Mapped[str] = mapped_column(String(200))
    name_ar: Mapped[str | None] = mapped_column(String(200))
    name_en: Mapped[str | None] = mapped_column(String(200))
    registration_code: Mapped[str] = mapped_column(
        String(32),
        unique=True,
        server_default=text("replace(gen_random_uuid()::text, '-', '')"),
    )
    address: Mapped[str] = mapped_column(Text)
    address_ar: Mapped[str | None] = mapped_column(Text)
    address_en: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(String(40))
    latitude: Mapped[float | None] = mapped_column(DOUBLE_PRECISION)
    longitude: Mapped[float | None] = mapped_column(DOUBLE_PRECISION)
    location_label: Mapped[str | None] = mapped_column(String(80))
    approach_locations: Mapped[list[dict]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb")
    )
    proximity_enabled: Mapped[bool] = mapped_column(server_default=false())
    apple_proximity_enabled: Mapped[bool] = mapped_column(server_default=false())
    google_proximity_enabled: Mapped[bool] = mapped_column(server_default=false())
    proximity_radius: Mapped[int | None] = mapped_column(server_default=text("100"))
    proximity_message: Mapped[str | None] = mapped_column(Text)
    proximity_message_ar: Mapped[str | None] = mapped_column(Text)
    proximity_message_en: Mapped[str | None] = mapped_column(Text)
    working_hours: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    is_active: Mapped[bool] = mapped_column(server_default=true())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.statement_timestamp(),
    )

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Index,
    String,
    Text,
    func,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.database import Base
from app.shared.bilingual import translation_constraint


class Merchant(Base):
    __tablename__ = "merchants"
    __table_args__ = (
        translation_constraint("merchants", "name", 200),
        translation_constraint("merchants", "business_type", 120),
        translation_constraint("merchants", "description", 4000),
        CheckConstraint("slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name="ck_merchants_slug"),
        CheckConstraint(
            "btrim(name) <> '' AND btrim(business_type) <> ''",
            name="ck_merchants_required_text",
        ),
        CheckConstraint(
            "marketing_daily_limit > 0", name="ck_merchants_marketing_daily_limit"
        ),
        Index("ix_merchants_status_created", "is_active", "created_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(200))
    name_ar: Mapped[str | None] = mapped_column(String(200))
    name_en: Mapped[str | None] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(120), unique=True)
    logo: Mapped[str | None] = mapped_column(String(80))
    business_type: Mapped[str] = mapped_column(String(120))
    business_type_ar: Mapped[str | None] = mapped_column(String(120))
    business_type_en: Mapped[str | None] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(40))
    email: Mapped[str | None] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    description_ar: Mapped[str | None] = mapped_column(Text)
    description_en: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(server_default=true())
    marketing_enabled: Mapped[bool] = mapped_column(server_default=true())
    marketing_daily_limit: Mapped[int] = mapped_column(server_default=text("3"))
    reward_alerts_enabled: Mapped[bool] = mapped_column(server_default=text("false"))
    customer_proof_version: Mapped[int] = mapped_column(
        BigInteger, server_default=text("0")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.statement_timestamp(),
    )

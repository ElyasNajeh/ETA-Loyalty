from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.database import Base


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["merchant_id", "branch_id"],
            ["branches.merchant_id", "branches.id"],
            name="fk_audit_logs_branch_scope",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "branch_id IS NULL OR merchant_id IS NOT NULL",
            name="ck_audit_logs_branch_scope",
        ),
        CheckConstraint(
            "actor_user_id IS NOT NULL OR action = 'customer.recovery_consumed' OR "
            "(entity_type = 'marketing_campaign' AND merchant_id IS NOT NULL AND "
            "action IN ('marketing.campaign_started', 'marketing.campaign_blocked'))",
            name="ck_audit_logs_actor",
        ),
        CheckConstraint(
            "jsonb_typeof(details) = 'object'", name="ck_audit_logs_details"
        ),
        Index("ix_audit_logs_merchant_created", "merchant_id", "created_at"),
        Index("ix_audit_logs_entity_created", "entity_type", "entity_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    merchant_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("merchants.id", name="fk_audit_logs_merchant", ondelete="RESTRICT"),
    )
    branch_id: Mapped[UUID | None]
    actor_user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", name="fk_audit_logs_actor", ondelete="RESTRICT"),
    )
    action: Mapped[str] = mapped_column(String(80))
    entity_type: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[UUID]
    details: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.statement_timestamp()
    )

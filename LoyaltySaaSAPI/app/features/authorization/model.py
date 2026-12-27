from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.database import Base
from app.features.authorization.registry import PERMISSION_CODE_PATTERN

if TYPE_CHECKING:
    from app.features.users.model import User


class Role(Base):
    __tablename__ = "roles"
    __table_args__ = (
        CheckConstraint(
            "name IN ('SUPER_ADMIN', 'MERCHANT_OWNER', 'EMPLOYEE')",
            name="ck_roles_system_name",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(32), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    users: Mapped[list["User"]] = relationship(
        back_populates="role", lazy="raise", passive_deletes="all"
    )


class Permission(Base):
    __tablename__ = "permissions"
    __table_args__ = (
        CheckConstraint(
            f"code ~ '{PERMISSION_CODE_PATTERN}'", name="ck_permissions_code"
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    code: Mapped[str] = mapped_column(String(120), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)


class UserPermission(Base):
    __tablename__ = "user_permissions"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", name="fk_user_permissions_user", ondelete="RESTRICT"),
        primary_key=True,
    )
    permission_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "permissions.id", name="fk_user_permissions_permission", ondelete="RESTRICT"
        ),
        primary_key=True,
        index=True,
    )
    granted_by: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", name="fk_user_permissions_grantor", ondelete="RESTRICT"),
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    permission: Mapped[Permission] = relationship(lazy="raise")
    user: Mapped["User"] = relationship(
        foreign_keys=[user_id], back_populates="permission_grants", lazy="raise"
    )
    grantor: Mapped["User"] = relationship(
        foreign_keys=[granted_by], back_populates="permissions_granted", lazy="raise"
    )

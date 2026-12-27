from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    func,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.database import Base
from app.features.authorization.registry import ROLE_IDS, RoleName

if TYPE_CHECKING:
    from app.features.auth.model import AuthSession
    from app.features.authorization.model import Role, UserPermission

USERNAME_INDEX = "uq_users_username_ci"
EMAIL_INDEX = "uq_users_email_ci"
CASE_COLLATION = "und-x-icu"
OWNER_ROLE = ROLE_IDS[RoleName.MERCHANT_OWNER]
EMPLOYEE_ROLE = ROLE_IDS[RoleName.EMPLOYEE]
SUPER_ADMIN_ROLE = ROLE_IDS[RoleName.SUPER_ADMIN]


class User(Base):
    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    full_name: Mapped[str] = mapped_column(String(200))
    username: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(255))
    password_hash: Mapped[str] = mapped_column(String(255))
    role_id: Mapped[UUID] = mapped_column(
        ForeignKey("roles.id", name="fk_users_role", ondelete="RESTRICT"),
    )
    merchant_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("merchants.id", name="fk_users_merchant", ondelete="RESTRICT"),
    )
    branch_id: Mapped[UUID | None]
    is_active: Mapped[bool] = mapped_column(server_default=true())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.statement_timestamp(),
    )

    sessions: Mapped[list["AuthSession"]] = relationship(
        back_populates="user", passive_deletes="all", lazy="raise"
    )
    role: Mapped["Role"] = relationship(back_populates="users", lazy="raise")
    permission_grants: Mapped[list["UserPermission"]] = relationship(
        foreign_keys="UserPermission.user_id",
        back_populates="user",
        lazy="raise",
        passive_deletes="all",
    )
    permissions_granted: Mapped[list["UserPermission"]] = relationship(
        foreign_keys="UserPermission.granted_by",
        back_populates="grantor",
        lazy="raise",
        passive_deletes="all",
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["merchant_id", "branch_id"],
            ["branches.merchant_id", "branches.id"],
            name="fk_users_merchant_branch",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            f"(role_id = '{SUPER_ADMIN_ROLE}' AND merchant_id IS NULL AND branch_id IS NULL) OR "
            f"(role_id = '{OWNER_ROLE}' AND merchant_id IS NOT NULL AND branch_id IS NULL) OR "
            f"(role_id = '{EMPLOYEE_ROLE}' AND merchant_id IS NOT NULL AND branch_id IS NOT NULL)",
            name="ck_users_role_scope",
        ),
        Index(
            "uq_users_primary_merchant_owner",
            "merchant_id",
            unique=True,
            postgresql_where=text(f"role_id = '{OWNER_ROLE}'"),
        ),
        Index("ix_users_merchant_branch", "merchant_id", "branch_id"),
        CheckConstraint("btrim(full_name) <> ''", name="ck_users_full_name_nonblank"),
        CheckConstraint("btrim(username) <> ''", name="ck_users_username_nonblank"),
        CheckConstraint("btrim(email) <> ''", name="ck_users_email_nonblank"),
        Index("ix_users_role_active", "role_id", "is_active"),
        Index(
            USERNAME_INDEX,
            text(f'lower(username::text COLLATE "{CASE_COLLATION}")'),
            unique=True,
        ),
        Index(
            EMAIL_INDEX,
            text(f'lower(email::text COLLATE "{CASE_COLLATION}")'),
            unique=True,
        ),
    )


USER_PROFILE_COLUMNS = (
    User.id,
    User.full_name,
    User.username,
    User.email,
    User.is_active,
    User.created_at,
    User.updated_at,
    User.merchant_id,
    User.branch_id,
)

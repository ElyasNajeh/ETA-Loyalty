"""Add merchants, branches, and database-enforced administrative tenant scope."""

from uuid import UUID

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import postgresql as pg

revision = "0003_merchant_tenancy"
down_revision = "0002_administrative_identity"
branch_labels = None
depends_on = None

_SUPER_ADMIN = "c9c30743-83a7-45da-8091-4cb1f7a10701"
_OWNER = "c9c30743-83a7-45da-8091-4cb1f7a10702"
_EMPLOYEE = "c9c30743-83a7-45da-8091-4cb1f7a10703"
_BRANCH_READ_ID = UUID("e2107784-d14c-47f6-9dc9-6cf921954701")


def _connection() -> sa.Connection:
    if context.is_offline_mode():
        raise RuntimeError(
            "Task 03 requires an online migration to verify existing tenant data."
        )
    return op.get_bind()


def upgrade() -> None:
    connection = _connection()
    connection.execute(sa.text("LOCK TABLE users IN ACCESS EXCLUSIVE MODE"))
    if connection.scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM users WHERE role_id <> :platform)"),
        {"platform": UUID(_SUPER_ADMIN)},
    ):
        raise RuntimeError(
            "Task 02 contains unassigned Merchant Owners or Employees. Stop and review their real "
            "merchant and branch assignments before upgrading. Existing accounts were not changed."
        )

    op.create_table(
        "merchants",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("slug", sa.String(120), nullable=False, unique=True),
        sa.Column("logo", sa.String(80)),
        sa.Column("business_type", sa.String(120), nullable=False),
        sa.Column("phone", sa.String(40)),
        sa.Column("email", sa.String(255)),
        sa.Column("description", sa.Text()),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name="ck_merchants_slug"
        ),
        sa.CheckConstraint(
            "btrim(name) <> '' AND btrim(business_type) <> ''",
            name="ck_merchants_required_text",
        ),
    )
    op.create_index(
        "ix_merchants_status_created", "merchants", ["is_active", "created_at", "id"]
    )
    op.create_table(
        "branches",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("merchant_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("address", sa.Text(), nullable=False),
        sa.Column("phone", sa.String(40)),
        sa.Column("latitude", pg.DOUBLE_PRECISION()),
        sa.Column("longitude", pg.DOUBLE_PRECISION()),
        sa.Column(
            "proximity_enabled", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
        sa.Column("proximity_radius", sa.Integer()),
        sa.Column("proximity_message", sa.Text()),
        sa.Column("working_hours", pg.JSONB()),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["merchant_id"],
            ["merchants.id"],
            name="fk_branches_merchant",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("merchant_id", "id", name="uq_branches_merchant_id_id"),
        sa.CheckConstraint(
            "btrim(name) <> '' AND btrim(address) <> ''",
            name="ck_branches_required_text",
        ),
        sa.CheckConstraint("latitude BETWEEN -90 AND 90", name="ck_branches_latitude"),
        sa.CheckConstraint(
            "longitude BETWEEN -180 AND 180", name="ck_branches_longitude"
        ),
        sa.CheckConstraint("proximity_radius > 0", name="ck_branches_positive_radius"),
        sa.CheckConstraint(
            "NOT proximity_enabled OR (latitude IS NOT NULL AND longitude IS NOT NULL "
            "AND proximity_radius IS NOT NULL AND proximity_message IS NOT NULL AND btrim(proximity_message) <> '')",
            name="ck_branches_proximity_complete",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(working_hours) = 'object'",
            name="ck_branches_working_hours_object",
        ),
    )
    op.create_index(
        "ix_branches_merchant_status_created",
        "branches",
        ["merchant_id", "is_active", "created_at", "id"],
    )

    op.add_column("users", sa.Column("merchant_id", sa.Uuid()))
    op.add_column("users", sa.Column("branch_id", sa.Uuid()))
    op.create_foreign_key(
        "fk_users_merchant",
        "users",
        "merchants",
        ["merchant_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_users_merchant_branch",
        "users",
        "branches",
        ["merchant_id", "branch_id"],
        ["merchant_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "ck_users_role_scope",
        "users",
        f"(role_id = '{_SUPER_ADMIN}' AND merchant_id IS NULL AND branch_id IS NULL) OR "
        f"(role_id = '{_OWNER}' AND merchant_id IS NOT NULL AND branch_id IS NULL) OR "
        f"(role_id = '{_EMPLOYEE}' AND merchant_id IS NOT NULL AND branch_id IS NOT NULL)",
    )
    op.create_index(
        "uq_users_primary_merchant_owner",
        "users",
        ["merchant_id"],
        unique=True,
        postgresql_where=sa.text(f"role_id = '{_OWNER}'"),
    )
    op.create_index("ix_users_merchant_branch", "users", ["merchant_id", "branch_id"])
    connection.execute(
        sa.text(
            "INSERT INTO permissions (id, code, name, description) VALUES "
            "(:id, 'branch.read', 'View assigned branch', 'Read the branch to which the employee is assigned.')"
        ),
        {"id": _BRANCH_READ_ID},
    )


def downgrade() -> None:
    connection = _connection()
    connection.execute(
        sa.text(
            "LOCK TABLE merchants, branches, users, user_permissions IN ACCESS EXCLUSIVE MODE"
        )
    )
    if connection.scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM merchants) OR EXISTS (SELECT 1 FROM branches) "
            "OR EXISTS (SELECT 1 FROM users WHERE merchant_id IS NOT NULL) "
            "OR EXISTS (SELECT 1 FROM user_permissions WHERE permission_id = :permission)"
        ),
        {"permission": _BRANCH_READ_ID},
    ):
        raise RuntimeError(
            "Task 03 downgrade would discard tenant data or grants; restore from a reviewed backup."
        )
    connection.execute(
        sa.text("DELETE FROM permissions WHERE id = :id"), {"id": _BRANCH_READ_ID}
    )
    op.drop_index("ix_users_merchant_branch", table_name="users")
    op.drop_index("uq_users_primary_merchant_owner", table_name="users")
    op.drop_constraint("ck_users_role_scope", "users", type_="check")
    op.drop_constraint("fk_users_merchant_branch", "users", type_="foreignkey")
    op.drop_constraint("fk_users_merchant", "users", type_="foreignkey")
    op.drop_column("users", "branch_id")
    op.drop_column("users", "merchant_id")
    op.drop_table("branches")
    op.drop_table("merchants")

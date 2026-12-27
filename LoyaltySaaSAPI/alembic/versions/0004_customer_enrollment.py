"""Add merchant customers, branch registration codes, recovery, and audit events."""

from uuid import UUID

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0004_customer_enrollment"
down_revision = "0003_merchant_tenancy"
branch_labels = None
depends_on = None

_PERMISSIONS = (
    ("customers.view", "View customers", "List, search and view merchant customers."),
    (
        "customers.create",
        "Create customers",
        "Register customers at a merchant branch.",
    ),
    ("customers.update", "Update customers", "Update a customer's name or phone."),
    (
        "customers.recover",
        "Recover customers",
        "Issue a link after verifying customer identity.",
    ),
    (
        "customers.change_status",
        "Change customer status",
        "Activate or deactivate customers.",
    ),
)
_PERMISSION_IDS = tuple(
    UUID(f"e2107784-d14c-47f6-9dc9-6cf92195570{i}") for i in range(1, 6)
)


def _connection() -> sa.Connection:
    if context.is_offline_mode():
        raise RuntimeError(
            "Task 04 requires online migration to verify existing enrollment data."
        )
    return op.get_bind()


def upgrade() -> None:
    bind = _connection()
    op.add_column("branches", sa.Column("registration_code", sa.String(32)))
    op.execute(
        "UPDATE branches SET registration_code = replace(gen_random_uuid()::text, '-', '')"
    )
    op.alter_column(
        "branches",
        "registration_code",
        nullable=False,
        server_default=sa.text("replace(gen_random_uuid()::text, '-', '')"),
    )
    op.create_unique_constraint(
        "branches_registration_code_key", "branches", ["registration_code"]
    )
    op.create_check_constraint(
        "ck_branches_registration_code",
        "branches",
        "registration_code ~ '^[0-9a-f]{32}$'",
    )
    op.execute("""
        CREATE FUNCTION loyalty_keep_registration_code() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.registration_code IS DISTINCT FROM OLD.registration_code THEN
                RAISE EXCEPTION 'Registration codes are permanent' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER branches_keep_registration_code BEFORE UPDATE OF registration_code ON branches
        FOR EACH ROW EXECUTE FUNCTION loyalty_keep_registration_code()
    """)
    op.create_table(
        "customers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("merchant_id", sa.Uuid(), nullable=False),
        sa.Column("registration_branch_id", sa.Uuid(), nullable=False),
        sa.Column("full_name", sa.String(200), nullable=False),
        sa.Column("phone", sa.String(16), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("merchant_id", "phone", name="uq_customers_merchant_phone"),
        sa.ForeignKeyConstraint(
            ["merchant_id"],
            ["merchants.id"],
            name="fk_customers_merchant",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["merchant_id", "registration_branch_id"],
            ["branches.merchant_id", "branches.id"],
            name="fk_customers_registration_branch",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("btrim(full_name) <> ''", name="ck_customers_name"),
        sa.CheckConstraint(
            "phone ~ '^[+][1-9][0-9]{1,14}$'", name="ck_customers_phone"
        ),
    )
    op.create_index(
        "ix_customers_merchant_created",
        "customers",
        ["merchant_id", "created_at", "id"],
    )
    op.create_index(
        "ix_customers_merchant_branch_created",
        "customers",
        ["merchant_id", "registration_branch_id", "created_at", "id"],
    )
    op.create_index(
        "ix_customers_merchant_status_created",
        "customers",
        ["merchant_id", "is_active", "created_at", "id"],
    )
    op.execute("""
        CREATE FUNCTION loyalty_keep_customer_origin() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.merchant_id IS DISTINCT FROM OLD.merchant_id OR
               NEW.registration_branch_id IS DISTINCT FROM OLD.registration_branch_id THEN
                RAISE EXCEPTION 'Customer registration scope is permanent' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER customers_keep_origin BEFORE UPDATE OF merchant_id, registration_branch_id ON customers
        FOR EACH ROW EXECUTE FUNCTION loyalty_keep_customer_origin()
    """)
    op.create_table(
        "customer_recovery_tokens",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("issued_by", sa.Uuid(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name="fk_customer_recovery_customer",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["issued_by"],
            ["users.id"],
            name="fk_customer_recovery_issuer",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "expires_at > created_at", name="ck_customer_recovery_expiry"
        ),
        sa.CheckConstraint(
            "used_at IS NULL OR revoked_at IS NULL",
            name="ck_customer_recovery_terminal_state",
        ),
    )
    op.create_index(
        "uq_customer_recovery_outstanding",
        "customer_recovery_tokens",
        ["customer_id"],
        unique=True,
        postgresql_where=sa.text("used_at IS NULL AND revoked_at IS NULL"),
    )
    op.create_index(
        "ix_customer_recovery_history",
        "customer_recovery_tokens",
        ["customer_id", "created_at"],
    )
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("merchant_id", sa.Uuid()),
        sa.Column("branch_id", sa.Uuid()),
        sa.Column("actor_user_id", sa.Uuid()),
        sa.Column("action", sa.String(80), nullable=False),
        sa.Column("entity_type", sa.String(40), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("details", JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.statement_timestamp(),
        ),
        sa.ForeignKeyConstraint(
            ["merchant_id"],
            ["merchants.id"],
            name="fk_audit_logs_merchant",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="fk_audit_logs_actor",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["merchant_id", "branch_id"],
            ["branches.merchant_id", "branches.id"],
            name="fk_audit_logs_branch_scope",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "branch_id IS NULL OR merchant_id IS NOT NULL",
            name="ck_audit_logs_branch_scope",
        ),
        sa.CheckConstraint(
            "actor_user_id IS NOT NULL OR action = 'customer.recovery_consumed'",
            name="ck_audit_logs_actor",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(details) = 'object'", name="ck_audit_logs_details"
        ),
    )
    op.create_index(
        "ix_audit_logs_merchant_created", "audit_logs", ["merchant_id", "created_at"]
    )
    op.create_index(
        "ix_audit_logs_entity_created",
        "audit_logs",
        ["entity_type", "entity_id", "created_at"],
    )
    op.execute("""
        CREATE FUNCTION loyalty_reject_audit_changes() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Audit events are append-only' USING ERRCODE = '23514';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER audit_logs_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_logs
        FOR EACH STATEMENT EXECUTE FUNCTION loyalty_reject_audit_changes()
    """)
    bind.execute(
        sa.text(
            "INSERT INTO permissions (id, code, name, description) VALUES (:id, :code, :name, :description)"
        ),
        [
            {"id": id_, "code": code, "name": name, "description": description}
            for id_, (code, name, description) in zip(
                _PERMISSION_IDS, _PERMISSIONS, strict=True
            )
        ],
    )


def downgrade() -> None:
    bind = _connection()
    bind.execute(
        sa.text(
            "LOCK TABLE branches, customers, customer_recovery_tokens, audit_logs, user_permissions "
            "IN ACCESS EXCLUSIVE MODE"
        )
    )
    if bind.scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM branches) OR EXISTS (SELECT 1 FROM customers) "
            "OR EXISTS (SELECT 1 FROM customer_recovery_tokens) OR EXISTS (SELECT 1 FROM audit_logs) "
            "OR EXISTS (SELECT 1 FROM user_permissions WHERE permission_id = ANY(:ids))"
        ),
        {"ids": list(_PERMISSION_IDS)},
    ):
        raise RuntimeError(
            "Task 04 downgrade would discard registration links, customer data or audit history."
        )
    bind.execute(
        sa.text("DELETE FROM permissions WHERE id = ANY(:ids)"),
        {"ids": list(_PERMISSION_IDS)},
    )
    op.drop_table("audit_logs")
    op.execute("DROP FUNCTION loyalty_reject_audit_changes()")
    op.drop_table("customer_recovery_tokens")
    op.drop_table("customers")
    op.execute("DROP FUNCTION loyalty_keep_customer_origin()")
    op.execute("DROP TRIGGER branches_keep_registration_code ON branches")
    op.execute("DROP FUNCTION loyalty_keep_registration_code()")
    op.drop_constraint("ck_branches_registration_code", "branches", type_="check")
    op.drop_constraint("branches_registration_code_key", "branches", type_="unique")
    op.drop_column("branches", "registration_code")

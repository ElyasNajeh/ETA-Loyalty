"""Unify administrative identities and preserve session history."""

import json
from base64 import b64decode
from pathlib import Path
from unicodedata import category, normalize
from uuid import UUID

import sqlalchemy as sa
from alembic import context, op
from argon2 import Type, extract_parameters
from argon2.exceptions import InvalidHashError
from email_validator import EmailNotValidError, validate_email
from sqlalchemy.dialects import postgresql

revision = "0002_administrative_identity"
down_revision = "0001_foundation"
branch_labels = None
depends_on = None

_ROLES = {
    "SUPER_ADMIN": UUID("c9c30743-83a7-45da-8091-4cb1f7a10701"),
    "MERCHANT_OWNER": UUID("c9c30743-83a7-45da-8091-4cb1f7a10702"),
    "EMPLOYEE": UUID("c9c30743-83a7-45da-8091-4cb1f7a10703"),
}


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    values = {}
    for key, value in pairs:
        if key in values:
            raise ValueError("Repeated key in administrator mapping.")
        values[key] = value
    return values


def _legacy_profiles(bind: sa.Connection) -> list[dict]:
    if not bind.scalar(sa.text("SELECT EXISTS (SELECT 1 FROM admins)")):
        return []
    path = context.get_x_argument(as_dictionary=True).get("legacy_platform_admin_names")
    if not path:
        raise RuntimeError(
            "Legacy admin profiles require explicit platform-role confirmation and verified full names. "
            "See the Task 02 migration instructions before retrying."
        )
    try:
        with Path(path).open(encoding="utf-8") as source:
            names = json.load(source, object_pairs_hook=_unique_keys)
    except (OSError, ValueError):
        raise RuntimeError(
            "Unable to read the reviewed legacy administrator mapping."
        ) from None
    if not isinstance(names, dict):
        raise RuntimeError("The reviewed mapping must be a JSON object.")

    profiles = []
    usernames = set()
    emails = set()
    for row in bind.execute(
        sa.text("SELECT id, username, email, password_hash FROM admins")
    ).mappings():
        legacy_id = str(row["id"])
        name = names.pop(legacy_id, None)
        if not isinstance(name, str):
            raise RuntimeError(
                "A verified full name is required for every confirmed platform administrator."
            )
        full_name = normalize("NFC", name.strip())
        username = normalize(
            "NFC", normalize("NFC", row["username"].strip()).casefold()
        )
        if (
            not 1 <= len(full_name) <= 200
            or any(category(ch) == "Cc" for ch in full_name)
            or not 1 <= len(username) <= 100
            or not any(ch.isalnum() for ch in username)
            or any(
                ch not in "._-" and category(ch)[0] not in {"L", "M", "N"}
                for ch in username
            )
        ):
            raise RuntimeError(
                "A legacy administrator profile does not meet the new identity constraints."
            )
        try:
            email = normalize(
                "NFC",
                validate_email(
                    row["email"], check_deliverability=False
                ).normalized.lower(),
            )
        except EmailNotValidError:
            raise RuntimeError(
                "A legacy email needs manual review before migration."
            ) from None
        if len(email) > 255 or username in usernames or email in emails:
            raise RuntimeError(
                "Legacy profiles conflict after username or email normalization."
            )
        usernames.add(username)
        emails.add(email)

        try:
            password_hash = row["password_hash"]
            params = extract_parameters(password_hash)
            for part in password_hash.split("$")[-2:]:
                b64decode(part + "=" * (-len(part) % 4), validate=True)
            if (
                params.type != Type.ID
                or params.version != 19
                or not 8 <= params.memory_cost <= 131072
                or not 1 <= params.time_cost <= 6
                or not 1 <= params.parallelism <= 4
            ):
                raise ValueError
        except (InvalidHashError, ValueError):
            raise RuntimeError(
                "A legacy credential requires an approved migration or recovery plan."
            ) from None
        profiles.append(
            {
                "id": row["id"],
                "full_name": full_name,
                "username": username,
                "email": email,
            }
        )
    if names:
        raise RuntimeError(
            "The reviewed mapping contains IDs absent from the legacy administrator table."
        )
    return profiles


def _seed_roles(bind: sa.Connection) -> None:
    bind.execute(
        sa.text(
            "INSERT INTO roles (id, name) VALUES (:id, :name) ON CONFLICT (name) DO NOTHING"
        ),
        [{"id": role_id, "name": name} for name, role_id in _ROLES.items()],
    )


def _require_online() -> sa.Connection:
    if context.is_offline_mode():
        raise RuntimeError(
            "Task 02 requires an online migration for legacy data safety checks."
        )
    return op.get_bind()


def upgrade() -> None:
    bind = _require_online()
    bind.execute(sa.text("LOCK TABLE admins, auth_sessions IN ACCESS EXCLUSIVE MODE"))
    if bind.scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM admins WHERE id <= 0) "
            "OR EXISTS (SELECT 1 FROM auth_sessions WHERE id <= 0)"
        )
    ):
        raise RuntimeError(
            "Legacy identifiers outside the supported range require manual review."
        )
    profiles = _legacy_profiles(bind)
    op.create_table(
        "roles",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(32), nullable=False, unique=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "name IN ('SUPER_ADMIN', 'MERCHANT_OWNER', 'EMPLOYEE')",
            name="ck_roles_system_name",
        ),
    )
    _seed_roles(bind)
    op.rename_table("admins", "users")
    op.add_column("users", sa.Column("full_name", sa.String(200)))
    op.add_column("users", sa.Column("role_id", sa.Uuid()))
    op.add_column(
        "users",
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
    )
    if profiles:
        bind.execute(
            sa.text(
                "UPDATE users SET full_name=:full_name, username=:username, email=:email WHERE id=:id"
            ),
            profiles,
        )
        bind.execute(
            sa.text("UPDATE users SET role_id=:role"), {"role": _ROLES["SUPER_ADMIN"]}
        )
    for name in ("full_name", "role_id"):
        op.alter_column("users", name, nullable=False)
    for name in ("full_name", "username", "email"):
        op.create_check_constraint(
            f"ck_users_{name}_nonblank", "users", f"btrim({name}) <> ''"
        )
    op.create_foreign_key(
        "fk_users_role", "users", "roles", ["role_id"], ["id"], ondelete="RESTRICT"
    )
    op.create_index("ix_users_role_active", "users", ["role_id", "is_active"])
    op.execute("ALTER INDEX uq_admins_username_ci RENAME TO uq_users_username_ci")
    op.execute("ALTER INDEX uq_admins_email_ci RENAME TO uq_users_email_ci")
    op.execute("ALTER TABLE users RENAME CONSTRAINT admins_pkey TO users_pkey")

    op.drop_constraint("fk_auth_sessions_admin_id", "auth_sessions", type_="foreignkey")
    op.alter_column("auth_sessions", "admin_id", new_column_name="user_id")
    op.alter_column("auth_sessions", "token_hash", new_column_name="refresh_token_hash")
    op.execute(
        "ALTER INDEX ix_auth_sessions_admin_id RENAME TO ix_auth_sessions_user_id"
    )
    op.execute(
        "ALTER TABLE auth_sessions RENAME CONSTRAINT uq_auth_sessions_token_hash TO uq_auth_sessions_refresh_token_hash"
    )
    for table, column, prefix in (
        ("users", "id", "00000000-0000-4000-8001-"),
        ("auth_sessions", "user_id", "00000000-0000-4000-8001-"),
        ("auth_sessions", "id", "00000000-0000-4000-8002-"),
    ):
        if column == "id":
            op.alter_column(table, column, server_default=None)
        op.alter_column(
            table,
            column,
            type_=sa.Uuid(),
            postgresql_using=f"('{prefix}' || lpad(to_hex({column}::bigint), 12, '0'))::uuid",
        )
    op.execute("DROP SEQUENCE admins_id_seq, auth_sessions_id_seq")
    op.create_foreign_key(
        "fk_auth_sessions_user",
        "auth_sessions",
        "users",
        ["user_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.add_column(
        "auth_sessions",
        sa.Column(
            "last_used_at", sa.DateTime(timezone=True), server_default=sa.func.now()
        ),
    )
    op.execute(
        "UPDATE auth_sessions SET last_used_at = created_at, revoked_at = COALESCE(revoked_at, now())"
    )
    op.alter_column("auth_sessions", "last_used_at", nullable=False)
    op.add_column(
        "auth_sessions",
        sa.Column(
            "refresh_generation", sa.BigInteger(), server_default="0", nullable=False
        ),
    )
    op.create_check_constraint(
        "ck_auth_sessions_refresh_generation",
        "auth_sessions",
        "refresh_generation >= 0",
    )
    op.add_column("auth_sessions", sa.Column("ip_address", postgresql.INET()))
    op.add_column("auth_sessions", sa.Column("user_agent", sa.Text()))
    op.create_index(
        "ix_auth_sessions_active_user",
        "auth_sessions",
        ["user_id", "expires_at"],
        postgresql_where=sa.text("revoked_at IS NULL"),
    )

    op.create_table(
        "permissions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("code", sa.String(120), nullable=False, unique=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text()),
        sa.CheckConstraint(
            "code ~ '^[a-z][a-z0-9_]*[.][a-z][a-z0-9_]*$'", name="ck_permissions_code"
        ),
    )
    op.create_table(
        "user_permissions",
        sa.Column("user_id", sa.Uuid(), primary_key=True),
        sa.Column("permission_id", sa.Uuid(), primary_key=True),
        sa.Column("granted_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_user_permissions_user",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["permission_id"],
            ["permissions.id"],
            name="fk_user_permissions_permission",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["granted_by"],
            ["users.id"],
            name="fk_user_permissions_grantor",
            ondelete="RESTRICT",
        ),
    )
    op.create_index(
        "ix_user_permissions_permission_id", "user_permissions", ["permission_id"]
    )
    op.create_index(
        "ix_user_permissions_granted_by", "user_permissions", ["granted_by"]
    )


def downgrade() -> None:
    bind = _require_online()
    bind.execute(
        sa.text(
            "LOCK TABLE users, auth_sessions, permissions, user_permissions IN ACCESS EXCLUSIVE MODE"
        )
    )
    if bind.scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM users) OR EXISTS (SELECT 1 FROM auth_sessions) "
            "OR EXISTS (SELECT 1 FROM permissions) OR EXISTS (SELECT 1 FROM user_permissions)"
        )
    ):
        raise RuntimeError(
            "Downgrade would lose administrative identity or session data. Restore from a reviewed backup."
        )

    op.drop_table("user_permissions")
    op.drop_table("permissions")
    op.drop_index("ix_auth_sessions_active_user", table_name="auth_sessions")
    op.drop_constraint(
        "ck_auth_sessions_refresh_generation", "auth_sessions", type_="check"
    )
    for name in ("ip_address", "user_agent", "last_used_at", "refresh_generation"):
        op.drop_column("auth_sessions", name)
    op.drop_constraint("fk_auth_sessions_user", "auth_sessions", type_="foreignkey")
    op.drop_index("ix_users_role_active", table_name="users")
    op.drop_constraint("fk_users_role", "users", type_="foreignkey")
    for name in ("full_name", "username", "email"):
        op.drop_constraint(f"ck_users_{name}_nonblank", "users", type_="check")
    for name in ("full_name", "role_id", "is_active"):
        op.drop_column("users", name)
    for table, column in (
        ("users", "id"),
        ("auth_sessions", "id"),
        ("auth_sessions", "user_id"),
    ):
        op.alter_column(
            table, column, type_=sa.Integer(), postgresql_using="NULL::integer"
        )
    op.rename_table("users", "admins")
    op.alter_column("auth_sessions", "user_id", new_column_name="admin_id")
    op.alter_column("auth_sessions", "refresh_token_hash", new_column_name="token_hash")
    op.execute("ALTER TABLE admins RENAME CONSTRAINT users_pkey TO admins_pkey")
    op.execute("ALTER INDEX uq_users_username_ci RENAME TO uq_admins_username_ci")
    op.execute("ALTER INDEX uq_users_email_ci RENAME TO uq_admins_email_ci")
    op.execute(
        "ALTER INDEX ix_auth_sessions_user_id RENAME TO ix_auth_sessions_admin_id"
    )
    op.execute(
        "ALTER TABLE auth_sessions RENAME CONSTRAINT uq_auth_sessions_refresh_token_hash TO uq_auth_sessions_token_hash"
    )
    for table in ("admins", "auth_sessions"):
        op.execute(f"CREATE SEQUENCE {table}_id_seq AS integer OWNED BY {table}.id")
        op.alter_column(
            table, "id", server_default=sa.text(f"nextval('{table}_id_seq'::regclass)")
        )
    op.create_foreign_key(
        "fk_auth_sessions_admin_id",
        "auth_sessions",
        "admins",
        ["admin_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_table("roles")

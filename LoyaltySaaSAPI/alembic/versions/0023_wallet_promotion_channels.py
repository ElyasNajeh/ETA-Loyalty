"""Enable independent Wallet campaign delivery and branch proximity channels."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0023_wallet_promotion_channels"
down_revision = "0022_stamp_design"

_PROVIDERS = (
    ("marketing_campaigns", "ck_marketing_campaign_provider"),
    ("marketing_birthday_schedules", "ck_marketing_birthday_provider"),
)
_PROXIMITY = ("apple_proximity_enabled", "google_proximity_enabled")


def upgrade() -> None:
    for table, constraint in _PROVIDERS:
        op.add_column(
            table,
            sa.Column(
                "delivery_provider",
                sa.String(6),
                nullable=False,
                server_default="GOOGLE",
            ),
        )
        op.create_check_constraint(
            constraint, table, "delivery_provider IN ('GOOGLE', 'APPLE', 'BOTH')"
        )
    recipients = "marketing_campaign_recipients"
    op.add_column(
        recipients,
        sa.Column(
            "apple_status",
            postgresql.ENUM(name="marketing_recipient_status", create_type=False),
        ),
    )
    op.add_column(recipients, sa.Column("apple_pass_tag", sa.BigInteger()))
    op.add_column(recipients, sa.Column("apple_skip_reason", sa.String(64)))
    op.add_column(
        recipients, sa.Column("apple_accepted_at", sa.DateTime(timezone=True))
    )
    op.execute(
        "UPDATE marketing_campaign_recipients SET apple_status = 'SKIPPED', apple_skip_reason = 'APPLE_MARKETING_UNSUPPORTED' WHERE google_status IS NOT NULL"
    )
    op.create_index(
        "ix_marketing_recipient_apple_pending",
        recipients,
        ["campaign_id", "customer_id"],
        postgresql_where=sa.text("apple_status = 'PENDING'"),
    )
    for column in _PROXIMITY:
        op.add_column(
            "branches",
            sa.Column(column, sa.Boolean(), nullable=False, server_default=sa.false()),
        )
        op.execute(
            f"UPDATE branches SET {column} = proximity_enabled WHERE proximity_enabled"
        )
    op.execute("""
        CREATE FUNCTION branch_proximity_channels() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.proximity_enabled AND NOT (NEW.apple_proximity_enabled OR NEW.google_proximity_enabled) THEN
                    NEW.apple_proximity_enabled := true;
                    NEW.google_proximity_enabled := true;
                END IF;
            ELSIF NEW.proximity_enabled IS DISTINCT FROM OLD.proximity_enabled
                AND NEW.apple_proximity_enabled = OLD.apple_proximity_enabled
                AND NEW.google_proximity_enabled = OLD.google_proximity_enabled THEN
                    NEW.apple_proximity_enabled := NEW.proximity_enabled;
                    NEW.google_proximity_enabled := NEW.proximity_enabled;
            END IF;
            NEW.proximity_enabled := NEW.apple_proximity_enabled OR NEW.google_proximity_enabled;
            RETURN NEW;
        END;
        $$;
    """)
    op.execute("""
        CREATE TRIGGER branch_proximity_channels_before_write
        BEFORE INSERT OR UPDATE OF proximity_enabled, apple_proximity_enabled, google_proximity_enabled
        ON branches FOR EACH ROW EXECUTE FUNCTION branch_proximity_channels();
    """)
    op.add_column(
        "merchants",
        sa.Column(
            "reward_alerts_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column("marketing_campaigns", sa.Column("reward_origin_id", sa.UUID()))
    op.create_foreign_key(
        "fk_marketing_reward_origin",
        "marketing_campaigns",
        "loyalty_transactions",
        ["merchant_id", "reward_origin_id"],
        ["merchant_id", "id"],
        ondelete="RESTRICT",
    )
    op.add_column("marketing_campaigns", sa.Column("reward_floor", sa.BigInteger()))
    op.add_column("marketing_campaigns", sa.Column("reward_ceiling", sa.BigInteger()))
    op.create_check_constraint(
        "ck_marketing_reward_range",
        "marketing_campaigns",
        "(reward_origin_id IS NULL AND reward_floor IS NULL AND reward_ceiling IS NULL) OR (reward_origin_id IS NOT NULL AND reward_floor IS NOT NULL AND reward_ceiling IS NOT NULL AND reward_floor >= 0 AND reward_ceiling > reward_floor)",
    )


def downgrade() -> None:
    connection = op.get_bind()
    changed = connection.scalar(
        sa.text("""
        SELECT EXISTS (SELECT 1 FROM marketing_campaigns WHERE delivery_provider <> 'GOOGLE')
            OR EXISTS (SELECT 1 FROM marketing_birthday_schedules WHERE delivery_provider <> 'GOOGLE')
            OR EXISTS (SELECT 1 FROM marketing_campaign_recipients WHERE apple_pass_tag IS NOT NULL)
            OR EXISTS (SELECT 1 FROM branches WHERE apple_proximity_enabled <> google_proximity_enabled)
            OR EXISTS (SELECT 1 FROM merchants WHERE reward_alerts_enabled)
            OR EXISTS (SELECT 1 FROM marketing_campaigns WHERE reward_origin_id IS NOT NULL)
    """)
    )
    if changed:
        raise RuntimeError(
            "Cannot downgrade while provider-specific Wallet data exists."
        )
    op.drop_constraint(
        "ck_marketing_reward_range", "marketing_campaigns", type_="check"
    )
    op.drop_constraint(
        "fk_marketing_reward_origin", "marketing_campaigns", type_="foreignkey"
    )
    for column in ("reward_origin_id", "reward_floor", "reward_ceiling"):
        op.drop_column("marketing_campaigns", column)
    op.drop_column("merchants", "reward_alerts_enabled")
    op.execute("DROP TRIGGER branch_proximity_channels_before_write ON branches")
    op.execute("DROP FUNCTION branch_proximity_channels()")
    for column in _PROXIMITY:
        op.drop_column("branches", column)
    recipients = "marketing_campaign_recipients"
    op.drop_index("ix_marketing_recipient_apple_pending", table_name=recipients)
    for column in (
        "apple_accepted_at",
        "apple_skip_reason",
        "apple_pass_tag",
        "apple_status",
    ):
        op.drop_column(recipients, column)
    for table, constraint in reversed(_PROVIDERS):
        op.drop_constraint(constraint, table, type_="check")
        op.drop_column(table, "delivery_provider")

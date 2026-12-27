"""Enforce nonoverlapping subscription dates at the branch allocation level."""

from alembic import op
import sqlalchemy as sa

revision = "0014_branch_subscriptions"
down_revision = "0013_email_change"
branch_labels = None
depends_on = None


def _check_period(payment_predicate: str) -> None:
    op.execute(f"""
        CREATE OR REPLACE FUNCTION subscription_check_period() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE period subscriptions%ROWTYPE;
        BEGIN
            SELECT * INTO STRICT period FROM subscriptions WHERE id = NEW.id;
            IF period.branch_count <> (SELECT count(*) FROM subscription_branches WHERE subscription_id = period.id) THEN
                RAISE EXCEPTION 'Subscription coverage is incomplete.' USING ERRCODE = '23514';
            END IF;
            IF period.subscription_type <> 'TRIAL' AND NOT EXISTS (
                SELECT 1 FROM subscription_payments WHERE subscription_id = period.id AND {payment_predicate}
                    AND amount = period.final_price AND original_amount IS NOT DISTINCT FROM period.original_price
            ) THEN RAISE EXCEPTION 'Paid subscription requires a matching confirmed payment.' USING ERRCODE = '23514'; END IF;
            RETURN NULL;
        END $$
    """)


def upgrade() -> None:
    op.add_column(
        "subscription_branches", sa.Column("starts_at", sa.DateTime(timezone=True))
    )
    op.add_column(
        "subscription_branches", sa.Column("expires_at", sa.DateTime(timezone=True))
    )
    op.execute("DROP TRIGGER subscription_branches_history ON subscription_branches")
    op.execute("""
        UPDATE subscription_branches AS allocation
           SET starts_at = period.starts_at, expires_at = period.expires_at
          FROM subscriptions AS period WHERE period.id = allocation.subscription_id
    """)
    for column in ("starts_at", "expires_at"):
        op.alter_column("subscription_branches", column, nullable=False)
    op.create_unique_constraint(
        "uq_subscriptions_allocation_dates",
        "subscriptions",
        ["id", "starts_at", "expires_at"],
    )
    op.create_foreign_key(
        "fk_subscription_branches_dates",
        "subscription_branches",
        "subscriptions",
        ["subscription_id", "starts_at", "expires_at"],
        ["id", "starts_at", "expires_at"],
        onupdate="CASCADE",
    )
    op.execute("""
        ALTER TABLE subscription_branches ADD CONSTRAINT ex_subscription_branches_period
          EXCLUDE USING gist (branch_id WITH =, tstzrange(starts_at, expires_at, '[)') WITH &&)
    """)
    op.create_index(
        "ix_subscription_branches_branch_start",
        "subscription_branches",
        ["branch_id", "starts_at", "subscription_id"],
    )
    op.execute(
        "ALTER TABLE subscriptions DROP CONSTRAINT ex_subscriptions_merchant_period"
    )
    op.execute("""
        CREATE FUNCTION subscription_allocation_history() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                SELECT starts_at, expires_at INTO STRICT NEW.starts_at, NEW.expires_at
                  FROM subscriptions WHERE id = NEW.subscription_id AND merchant_id = NEW.merchant_id;
                RETURN NEW;
            END IF;
            IF TG_OP = 'UPDATE' AND pg_trigger_depth() > 1 AND
               ROW(NEW.subscription_id, NEW.merchant_id, NEW.branch_id, NEW.starts_at)
                 IS NOT DISTINCT FROM ROW(OLD.subscription_id, OLD.merchant_id, OLD.branch_id, OLD.starts_at) THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'Subscription allocations are immutable.' USING ERRCODE = '23514';
        END $$
    """)
    op.execute("""
        CREATE TRIGGER subscription_branches_history BEFORE INSERT OR UPDATE OR DELETE ON subscription_branches
          FOR EACH ROW EXECUTE FUNCTION subscription_allocation_history()
    """)
    op.drop_constraint(
        "ck_subscription_payments_branch", "subscription_payments", type_="check"
    )
    op.create_check_constraint(
        "ck_subscription_payments_branch",
        "subscription_payments",
        "payment_type <> 'BRANCH_UPGRADE' OR branch_id IS NOT NULL",
    )
    op.drop_index("uq_subscription_payments_period", table_name="subscription_payments")
    op.drop_index(
        "uq_subscription_payments_upgrade", table_name="subscription_payments"
    )
    op.create_index(
        "uq_subscription_payments_period",
        "subscription_payments",
        ["subscription_id"],
        unique=True,
        postgresql_where=sa.text("payment_type <> 'BRANCH_UPGRADE'"),
    )
    op.create_index(
        "uq_subscription_payments_upgrade",
        "subscription_payments",
        ["subscription_id", "branch_id"],
        unique=True,
        postgresql_where=sa.text("payment_type = 'BRANCH_UPGRADE'"),
    )
    _check_period("payment_type <> 'BRANCH_UPGRADE'")


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM subscription_payments WHERE payment_type <> 'BRANCH_UPGRADE' AND branch_id IS NOT NULL)
               OR EXISTS (SELECT 1 FROM subscriptions AS a JOIN subscriptions AS b
                          ON a.merchant_id = b.merchant_id AND a.id < b.id
                          AND a.starts_at < b.expires_at AND b.starts_at < a.expires_at) THEN
                RAISE EXCEPTION 'Downgrade cannot represent independent branch history.';
            END IF;
        END $$
    """)
    _check_period("branch_id IS NULL")
    op.drop_index(
        "uq_subscription_payments_upgrade", table_name="subscription_payments"
    )
    op.drop_index("uq_subscription_payments_period", table_name="subscription_payments")
    op.create_index(
        "uq_subscription_payments_period",
        "subscription_payments",
        ["subscription_id"],
        unique=True,
        postgresql_where=sa.text("branch_id IS NULL"),
    )
    op.create_index(
        "uq_subscription_payments_upgrade",
        "subscription_payments",
        ["subscription_id", "branch_id"],
        unique=True,
        postgresql_where=sa.text("branch_id IS NOT NULL"),
    )
    op.drop_constraint(
        "ck_subscription_payments_branch", "subscription_payments", type_="check"
    )
    op.create_check_constraint(
        "ck_subscription_payments_branch",
        "subscription_payments",
        "(payment_type = 'BRANCH_UPGRADE') = (branch_id IS NOT NULL)",
    )
    op.execute("""
        ALTER TABLE subscriptions ADD CONSTRAINT ex_subscriptions_merchant_period
          EXCLUDE USING gist (merchant_id WITH =, tstzrange(starts_at, expires_at, '[)') WITH &&)
    """)
    op.drop_index(
        "ix_subscription_branches_branch_start", table_name="subscription_branches"
    )
    op.execute(
        "ALTER TABLE subscription_branches DROP CONSTRAINT ex_subscription_branches_period"
    )
    op.drop_constraint(
        "fk_subscription_branches_dates", "subscription_branches", type_="foreignkey"
    )
    op.drop_constraint(
        "uq_subscriptions_allocation_dates", "subscriptions", type_="unique"
    )
    op.execute("DROP TRIGGER subscription_branches_history ON subscription_branches")
    op.execute("DROP FUNCTION subscription_allocation_history()")
    op.execute("""
        CREATE TRIGGER subscription_branches_history BEFORE UPDATE OR DELETE ON subscription_branches
          FOR EACH ROW EXECUTE FUNCTION subscription_protect_history()
    """)
    op.drop_column("subscription_branches", "expires_at")
    op.drop_column("subscription_branches", "starts_at")

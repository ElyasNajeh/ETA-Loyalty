"""Add rewards and reconcile source-branch balances from the immutable ledger."""

from alembic import op

revision = "0006_rewards_redemption"
down_revision = "0005_loyalty_points"
branch_labels = None
depends_on = None

_LEGACY_SOURCES = """
    SELECT entry.id, entry.merchant_id, entry.customer_id, entry.created_at, entry.points_delta,
           coalesce(original.branch_id, entry.branch_id) AS branch_id
    FROM loyalty_transactions entry
    LEFT JOIN loyalty_transactions original ON original.id = entry.reversed_transaction_id
"""

_LEGACY_TYPE_CHECK = """
    (transaction_type = 'EARN' AND points_delta >= 0 AND reversed_transaction_id IS NULL
     AND reversal_reason IS NULL) OR (transaction_type = 'REVERSAL' AND points_delta <= 0
     AND reversed_transaction_id IS NOT NULL AND reversal_reason IS NOT NULL
     AND reversal_reason ~ '[^[:space:]]' AND char_length(reversal_reason) <= 500)
"""

_REWARD_TYPE_CHECK = """
    (transaction_type = 'EARN' AND points_delta >= 0 AND reward_id IS NULL AND reversed_transaction_id IS NULL
     AND reversal_reason IS NULL) OR (transaction_type = 'REDEEM' AND points_delta < 0 AND reward_id IS NOT NULL
     AND purchase_amount IS NULL AND reversed_transaction_id IS NULL AND reversal_reason IS NULL)
    OR (transaction_type = 'REVERSAL' AND reversed_transaction_id IS NOT NULL AND reversal_reason IS NOT NULL
        AND reversal_reason ~ '[^[:space:]]' AND char_length(reversal_reason) <= 500)
"""


def _validate_legacy_balances() -> None:
    op.execute(f"""
        DO $$
        DECLARE
            failures bigint;
            sample text;
        BEGIN
            WITH sources AS ({_LEGACY_SOURCES}), running AS (
                SELECT *, sum(points_delta) OVER (
                    PARTITION BY customer_id, branch_id ORDER BY created_at, id ROWS UNBOUNDED PRECEDING
                ) AS remaining FROM sources
            ), totals AS (
                SELECT customer_id, sum(points_delta) AS points FROM sources GROUP BY customer_id
            ), issues AS (
                SELECT format('merchant=%s customer=%s branch=%s transaction=%s remaining=%s',
                              merchant_id, customer_id, branch_id, id, remaining) AS detail
                FROM running WHERE remaining < 0 OR remaining > 9223372036854775807
                UNION ALL
                SELECT format('merchant=%s customer=%s ledger=%s stored=%s',
                              c.merchant_id, c.id, coalesce(t.points, 0), c.points_balance)
                FROM customers c LEFT JOIN totals t ON c.id = t.customer_id
                WHERE c.points_balance <> coalesce(t.points, 0)
            )
            SELECT count(*), (SELECT string_agg(detail, E'\\n') FROM (SELECT detail FROM issues LIMIT 20) first_issues)
            INTO failures, sample FROM issues;
            IF failures > 0 THEN
                RAISE EXCEPTION 'Cannot reconstruct loyalty branch balances: % incompatible records', failures
                    USING DETAIL = sample;
            END IF;
        END;
        $$
    """)


def _change_transaction_type(*, rewards: bool) -> None:
    # Replace the enum transactionally so the new value can be used in checks before commit.
    op.execute(
        "DROP TRIGGER loyalty_transactions_validate_reversal ON loyalty_transactions"
    )
    op.drop_constraint(
        "ck_loyalty_transactions_type", "loyalty_transactions", type_="check"
    )
    op.execute(
        "ALTER TYPE loyalty_transaction_type RENAME TO loyalty_transaction_type_previous"
    )
    values = "'EARN', 'REDEEM', 'REVERSAL'" if rewards else "'EARN', 'REVERSAL'"
    op.execute(f"CREATE TYPE loyalty_transaction_type AS ENUM ({values})")
    op.execute("""
        ALTER TABLE loyalty_transactions ALTER COLUMN transaction_type TYPE loyalty_transaction_type
        USING transaction_type::text::loyalty_transaction_type
    """)
    op.execute("DROP TYPE loyalty_transaction_type_previous")
    op.create_check_constraint(
        "ck_loyalty_transactions_type",
        "loyalty_transactions",
        _REWARD_TYPE_CHECK if rewards else _LEGACY_TYPE_CHECK,
    )
    original_type = (
        "original.transaction_type IN ('EARN', 'REDEEM')"
        if rewards
        else "original.transaction_type = 'EARN'"
    )
    reward_match = (
        (
            "AND original.reward_id IS NOT DISTINCT FROM NEW.reward_id "
            "AND original.reward_snapshot IS NOT DISTINCT FROM NEW.reward_snapshot"
        )
        if rewards
        else ""
    )
    op.execute(f"""
        CREATE OR REPLACE FUNCTION loyalty_validate_reversal() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM loyalty_transactions AS original
                WHERE original.id = NEW.reversed_transaction_id AND original.merchant_id = NEW.merchant_id
                AND original.customer_id = NEW.customer_id AND {original_type}
                AND original.points_delta::numeric = -NEW.points_delta::numeric AND original.currency = NEW.currency
                AND original.purchase_amount IS NOT DISTINCT FROM NEW.purchase_amount
                AND original.settings_snapshot = NEW.settings_snapshot {reward_match}
            ) THEN
                RAISE EXCEPTION 'Reversal must match its original transaction' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER loyalty_transactions_validate_reversal BEFORE INSERT ON loyalty_transactions
        FOR EACH ROW WHEN (NEW.transaction_type = 'REVERSAL') EXECUTE FUNCTION loyalty_validate_reversal()
    """)


def _protect_allocations() -> None:
    op.execute("""
        CREATE FUNCTION loyalty_check_allocations() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            entry loyalty_transactions%ROWTYPE;
            branch_count bigint;
            total numeric;
            invalid boolean;
        BEGIN
            IF TG_TABLE_NAME = 'loyalty_transactions' THEN
                entry := NEW;
            ELSE
                SELECT * INTO STRICT entry FROM loyalty_transactions WHERE id = NEW.transaction_id;
            END IF;
            SELECT count(*), coalesce(sum(a.points_delta), 0), coalesce(bool_or(
                CASE entry.transaction_type
                    WHEN 'EARN' THEN a.branch_id <> entry.branch_id
                    WHEN 'REDEEM' THEN a.points_delta >= 0
                    WHEN 'REVERSAL' THEN source.points_delta IS NULL OR a.points_delta::numeric <> -source.points_delta::numeric
                END
            ), false) INTO branch_count, total, invalid
            FROM loyalty_transaction_allocations a
            LEFT JOIN loyalty_transaction_allocations source
                ON source.transaction_id = entry.reversed_transaction_id AND source.branch_id = a.branch_id
            WHERE a.transaction_id = entry.id;

            IF branch_count = 0 OR total <> entry.points_delta OR invalid OR (
                entry.transaction_type = 'REVERSAL' AND branch_count <> (
                    SELECT count(*) FROM loyalty_transaction_allocations WHERE transaction_id = entry.reversed_transaction_id
                )
            ) THEN
                RAISE EXCEPTION 'Loyalty allocations do not match the transaction' USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END;
        $$
    """)
    for name, table in (
        ("loyalty_check_transaction_allocation", "loyalty_transactions"),
        ("loyalty_check_allocation_insert", "loyalty_transaction_allocations"),
    ):
        op.execute(f"""
            CREATE CONSTRAINT TRIGGER {name} AFTER INSERT ON {table}
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION loyalty_check_allocations()
        """)
    op.execute("""
        CREATE TRIGGER loyalty_allocations_keep_history BEFORE UPDATE OR DELETE OR TRUNCATE
        ON loyalty_transaction_allocations FOR EACH STATEMENT EXECUTE FUNCTION loyalty_keep_transaction()
    """)


def _protect_balances() -> None:
    op.execute("""
        CREATE FUNCTION loyalty_check_branch_balances() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            customer uuid;
            merchant uuid;
            total bigint;
        BEGIN
            IF TG_OP = 'TRUNCATE' THEN
                RAISE EXCEPTION 'Branch balances cannot be truncated' USING ERRCODE = '23514';
            ELSIF TG_TABLE_NAME = 'customers' THEN
                customer := NEW.id;
                merchant := NEW.merchant_id;
            ELSIF TG_OP = 'DELETE' THEN
                customer := OLD.customer_id;
                merchant := OLD.merchant_id;
            ELSE
                IF TG_OP = 'UPDATE' AND (OLD.customer_id, OLD.merchant_id, OLD.branch_id)
                    IS DISTINCT FROM (NEW.customer_id, NEW.merchant_id, NEW.branch_id) THEN
                    RAISE EXCEPTION 'Branch balance scope cannot change' USING ERRCODE = '23514';
                END IF;
                customer := NEW.customer_id;
                merchant := NEW.merchant_id;
            END IF;
            SELECT points_balance INTO total FROM customers WHERE id = customer AND merchant_id = merchant;
            IF FOUND AND total <> (
                SELECT coalesce(sum(points_balance), 0) FROM customer_branch_balances
                WHERE customer_id = customer AND merchant_id = merchant
            ) THEN
                RAISE EXCEPTION 'Customer total does not match branch balances' USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END;
        $$
    """)
    op.execute("""
        CREATE CONSTRAINT TRIGGER loyalty_check_total_balance AFTER INSERT OR UPDATE OF points_balance ON customers
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION loyalty_check_branch_balances()
    """)
    op.execute("""
        CREATE CONSTRAINT TRIGGER loyalty_check_branch_balance AFTER INSERT OR UPDATE OR DELETE ON customer_branch_balances
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION loyalty_check_branch_balances()
    """)
    op.execute("""
        CREATE TRIGGER loyalty_keep_branch_balances BEFORE TRUNCATE ON customer_branch_balances
        FOR EACH STATEMENT EXECUTE FUNCTION loyalty_check_branch_balances()
    """)


def upgrade() -> None:
    op.execute(
        "LOCK TABLE merchants, loyalty_settings, customers, loyalty_transactions IN ACCESS EXCLUSIVE MODE"
    )
    _validate_legacy_balances()
    op.execute(
        "CREATE TYPE reward_type AS ENUM ('FREE_ITEM', 'VOUCHER', 'PERCENTAGE_DISCOUNT', 'FIXED_DISCOUNT', 'CUSTOM')"
    )
    op.execute("""
        CREATE TABLE rewards (
            id UUID PRIMARY KEY,
            merchant_id UUID NOT NULL CONSTRAINT fk_rewards_merchant REFERENCES merchants ON DELETE RESTRICT,
            name VARCHAR(200) NOT NULL,
            description TEXT,
            reward_type reward_type NOT NULL,
            image_path VARCHAR(36),
            points_required BIGINT NOT NULL,
            reward_value NUMERIC(18,4),
            currency VARCHAR(3),
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_rewards_merchant_id_id UNIQUE (merchant_id, id),
            CONSTRAINT ck_rewards_name CHECK (btrim(name) <> ''),
            CONSTRAINT ck_rewards_points CHECK (points_required > 0),
            CONSTRAINT ck_rewards_image CHECK (image_path ~ '^[0-9a-f]{32}[.]png$'),
            CONSTRAINT ck_rewards_value CHECK (
                (reward_type IN ('FREE_ITEM', 'CUSTOM') AND reward_value IS NULL AND currency IS NULL) OR
                (reward_type = 'PERCENTAGE_DISCOUNT' AND reward_value IS NOT NULL AND reward_value > 0
                    AND reward_value <= 100 AND currency IS NULL) OR
                (reward_type IN ('VOUCHER', 'FIXED_DISCOUNT') AND reward_value IS NOT NULL AND reward_value > 0
                    AND reward_value <> 'NaN' AND currency IS NOT NULL AND currency ~ '^[A-Z]{3}$')
            )
        )
    """)
    op.create_index(
        "ix_rewards_merchant_created", "rewards", ["merchant_id", "created_at", "id"]
    )
    op.execute(
        "ALTER TABLE loyalty_settings ADD COLUMN allow_cross_branch_redemption BOOLEAN NOT NULL DEFAULT TRUE"
    )
    op.execute("""
        ALTER TABLE loyalty_transactions ADD COLUMN reward_id UUID, ADD COLUMN reward_snapshot JSONB,
            ADD CONSTRAINT uq_loyalty_transactions_merchant_id_id UNIQUE (merchant_id, id),
            ADD CONSTRAINT fk_loyalty_transactions_reward FOREIGN KEY (merchant_id, reward_id)
                REFERENCES rewards (merchant_id, id) ON DELETE RESTRICT,
            ADD CONSTRAINT ck_loyalty_transactions_reward_snapshot CHECK (
                (reward_id IS NULL AND reward_snapshot IS NULL) OR
                (reward_id IS NOT NULL AND reward_snapshot IS NOT NULL AND jsonb_typeof(reward_snapshot) = 'object')
            )
    """)
    op.execute(
        "CREATE INDEX ix_loyalty_transactions_reward ON loyalty_transactions (merchant_id, reward_id) WHERE reward_id IS NOT NULL"
    )
    _change_transaction_type(rewards=True)
    op.execute("""
        CREATE TABLE customer_branch_balances (
            merchant_id UUID NOT NULL,
            customer_id UUID NOT NULL,
            branch_id UUID NOT NULL,
            points_balance BIGINT NOT NULL DEFAULT 0,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT statement_timestamp(),
            PRIMARY KEY (customer_id, branch_id),
            CONSTRAINT fk_customer_branch_balances_customer FOREIGN KEY (merchant_id, customer_id)
                REFERENCES customers (merchant_id, id) ON DELETE RESTRICT,
            CONSTRAINT fk_customer_branch_balances_branch FOREIGN KEY (merchant_id, branch_id)
                REFERENCES branches (merchant_id, id) ON DELETE RESTRICT,
            CONSTRAINT ck_customer_branch_balances_points CHECK (points_balance >= 0)
        )
    """)
    op.execute("""
        CREATE TABLE loyalty_transaction_allocations (
            merchant_id UUID NOT NULL,
            transaction_id UUID NOT NULL,
            branch_id UUID NOT NULL,
            points_delta BIGINT NOT NULL,
            PRIMARY KEY (transaction_id, branch_id),
            CONSTRAINT fk_loyalty_allocations_transaction FOREIGN KEY (merchant_id, transaction_id)
                REFERENCES loyalty_transactions (merchant_id, id) ON DELETE RESTRICT,
            CONSTRAINT fk_loyalty_allocations_branch FOREIGN KEY (merchant_id, branch_id)
                REFERENCES branches (merchant_id, id) ON DELETE RESTRICT
        )
    """)
    op.execute(f"""
        INSERT INTO loyalty_transaction_allocations (merchant_id, transaction_id, branch_id, points_delta)
        SELECT merchant_id, id, branch_id, points_delta FROM ({_LEGACY_SOURCES}) AS source
    """)
    op.execute("""
        INSERT INTO customer_branch_balances (merchant_id, customer_id, branch_id, points_balance)
        SELECT a.merchant_id, t.customer_id, a.branch_id, sum(a.points_delta)
        FROM loyalty_transaction_allocations a JOIN loyalty_transactions t ON t.id = a.transaction_id
        GROUP BY a.merchant_id, t.customer_id, a.branch_id
    """)
    _protect_allocations()
    _protect_balances()
    op.execute("""
        INSERT INTO permissions (id, code, name, description) VALUES
            ('e2107784-d14c-47f6-9dc9-6cf921955709', 'rewards.view', 'View rewards', 'Read the merchant reward catalog.'),
            ('e2107784-d14c-47f6-9dc9-6cf921955710', 'rewards.redeem', 'Redeem rewards', 'Preview and confirm point redemptions.')
    """)


def downgrade() -> None:
    op.execute(
        "LOCK TABLE merchants, loyalty_settings, rewards, customers, loyalty_transactions IN ACCESS EXCLUSIVE MODE"
    )
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM loyalty_transactions WHERE transaction_type = 'REDEEM')
                OR EXISTS (SELECT 1 FROM rewards)
                OR EXISTS (SELECT 1 FROM loyalty_settings WHERE NOT allow_cross_branch_redemption)
                OR EXISTS (SELECT 1 FROM user_permissions JOIN permissions ON permissions.id = permission_id
                           WHERE code IN ('rewards.view', 'rewards.redeem')) THEN
                RAISE EXCEPTION 'Rewards downgrade would discard rewards, redemptions, settings, or grants';
            END IF;
        END;
        $$
    """)
    op.execute(
        "DELETE FROM permissions WHERE code IN ('rewards.view', 'rewards.redeem')"
    )
    op.execute("DROP TRIGGER loyalty_check_total_balance ON customers")
    op.execute(
        "DROP TRIGGER loyalty_check_transaction_allocation ON loyalty_transactions"
    )
    op.drop_table("loyalty_transaction_allocations")
    op.drop_table("customer_branch_balances")
    op.execute("DROP FUNCTION loyalty_check_allocations()")
    op.execute("DROP FUNCTION loyalty_check_branch_balances()")
    _change_transaction_type(rewards=False)
    op.execute("""
        ALTER TABLE loyalty_transactions DROP CONSTRAINT uq_loyalty_transactions_merchant_id_id,
            DROP CONSTRAINT fk_loyalty_transactions_reward, DROP COLUMN reward_id, DROP COLUMN reward_snapshot
    """)
    op.drop_column("loyalty_settings", "allow_cross_branch_redemption")
    op.drop_table("rewards")
    op.execute("DROP TYPE reward_type")

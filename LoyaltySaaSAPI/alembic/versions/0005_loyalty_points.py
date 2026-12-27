"""Add merchant loyalty settings, permanent customer codes, and an append-only points ledger."""

from alembic import op

revision = "0005_loyalty_points"
down_revision = "0004_customer_enrollment"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Block merchant provisioning until the backfill and default-settings trigger are installed.
    op.execute("LOCK TABLE merchants IN SHARE ROW EXCLUSIVE MODE")
    op.execute("""
        ALTER TABLE customers ADD COLUMN points_balance BIGINT NOT NULL DEFAULT 0,
            ADD CONSTRAINT ck_customers_points_balance CHECK (points_balance >= 0),
            ADD CONSTRAINT uq_customers_merchant_id_id UNIQUE (merchant_id, id),
            ADD COLUMN loyalty_code VARCHAR(32)
    """)
    op.execute(
        "UPDATE customers SET loyalty_code = replace(gen_random_uuid()::text, '-', '')"
    )
    op.execute("""
        ALTER TABLE customers ALTER COLUMN loyalty_code SET NOT NULL,
            ALTER COLUMN loyalty_code SET DEFAULT replace(gen_random_uuid()::text, '-', ''),
            ADD CONSTRAINT uq_customers_loyalty_code UNIQUE (loyalty_code),
            ADD CONSTRAINT ck_customers_loyalty_code CHECK (loyalty_code ~ '^[0-9a-f]{32}$')
    """)
    op.execute("""
        CREATE FUNCTION loyalty_keep_customer_code() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.loyalty_code IS DISTINCT FROM OLD.loyalty_code THEN
                RAISE EXCEPTION 'Loyalty codes are permanent' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER customers_keep_loyalty_code BEFORE UPDATE OF loyalty_code ON customers
        FOR EACH ROW EXECUTE FUNCTION loyalty_keep_customer_code()
    """)
    op.execute(
        "CREATE TYPE loyalty_earning_mode AS ENUM ('PURCHASE_BASED', 'VISIT_BASED', 'MANUAL')"
    )
    op.execute("CREATE TYPE loyalty_rounding_mode AS ENUM ('FLOOR', 'ROUND', 'CEIL')")
    op.execute("CREATE TYPE loyalty_transaction_type AS ENUM ('EARN', 'REVERSAL')")
    op.execute("""
        CREATE TABLE loyalty_settings (
            merchant_id UUID PRIMARY KEY CONSTRAINT fk_loyalty_settings_merchant REFERENCES merchants ON DELETE RESTRICT,
            earning_mode loyalty_earning_mode NOT NULL DEFAULT 'PURCHASE_BASED',
            purchase_amount_per_rule NUMERIC(18,4) NOT NULL DEFAULT 10,
            points_per_rule INTEGER NOT NULL DEFAULT 1,
            rounding_mode loyalty_rounding_mode NOT NULL DEFAULT 'FLOOR',
            currency VARCHAR(3) NOT NULL DEFAULT 'ILS',
            minimum_purchase_amount NUMERIC(18,4) NOT NULL DEFAULT 0,
            maximum_points_per_transaction INTEGER,
            version INTEGER NOT NULL DEFAULT 1,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_loyalty_settings_rule_amount
                CHECK (purchase_amount_per_rule > 0 AND purchase_amount_per_rule <> 'NaN'),
            CONSTRAINT ck_loyalty_settings_minimum
                CHECK (minimum_purchase_amount >= 0 AND minimum_purchase_amount <> 'NaN'),
            CONSTRAINT ck_loyalty_settings_points CHECK (points_per_rule > 0 AND maximum_points_per_transaction > 0),
            CONSTRAINT ck_loyalty_settings_currency CHECK (currency ~ '^[A-Z]{3}$'),
            CONSTRAINT ck_loyalty_settings_version CHECK (version > 0)
        )
    """)
    op.execute("INSERT INTO loyalty_settings (merchant_id) SELECT id FROM merchants")
    op.execute("""
        CREATE FUNCTION loyalty_provision_settings() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO loyalty_settings (merchant_id) VALUES (NEW.id);
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER merchants_provision_loyalty AFTER INSERT ON merchants
        FOR EACH ROW EXECUTE FUNCTION loyalty_provision_settings()
    """)
    op.execute("""
        CREATE TABLE loyalty_transactions (
            id UUID PRIMARY KEY,
            merchant_id UUID NOT NULL CONSTRAINT fk_loyalty_transactions_merchant REFERENCES merchants ON DELETE RESTRICT,
            branch_id UUID NOT NULL,
            customer_id UUID NOT NULL,
            actor_user_id UUID NOT NULL CONSTRAINT fk_loyalty_transactions_actor REFERENCES users ON DELETE RESTRICT,
            transaction_type loyalty_transaction_type NOT NULL,
            purchase_amount NUMERIC(18,4),
            currency VARCHAR(3) NOT NULL,
            points_delta BIGINT NOT NULL,
            balance_before BIGINT NOT NULL,
            balance_after BIGINT NOT NULL,
            settings_snapshot JSONB NOT NULL,
            reversed_transaction_id UUID,
            reversal_reason TEXT,
            idempotency_key UUID NOT NULL,
            request_hash VARCHAR(64) NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT statement_timestamp(),
            CONSTRAINT fk_loyalty_transactions_branch FOREIGN KEY (merchant_id, branch_id)
                REFERENCES branches (merchant_id, id) ON DELETE RESTRICT,
            CONSTRAINT fk_loyalty_transactions_customer FOREIGN KEY (merchant_id, customer_id)
                REFERENCES customers (merchant_id, id) ON DELETE RESTRICT,
            CONSTRAINT uq_loyalty_transactions_merchant_customer_id UNIQUE (merchant_id, customer_id, id),
            CONSTRAINT fk_loyalty_transactions_original FOREIGN KEY (merchant_id, customer_id, reversed_transaction_id)
                REFERENCES loyalty_transactions (merchant_id, customer_id, id) ON DELETE RESTRICT,
            CONSTRAINT uq_loyalty_transactions_idempotency UNIQUE (merchant_id, idempotency_key),
            CONSTRAINT uq_loyalty_transactions_reversal UNIQUE (reversed_transaction_id),
            CONSTRAINT ck_loyalty_transactions_balance
                CHECK (balance_before >= 0 AND balance_after >= 0 AND balance_after - balance_before = points_delta),
            CONSTRAINT ck_loyalty_transactions_amount CHECK (purchase_amount >= 0 AND purchase_amount <> 'NaN'),
            CONSTRAINT ck_loyalty_transactions_currency CHECK (currency ~ '^[A-Z]{3}$'),
            CONSTRAINT ck_loyalty_transactions_snapshot CHECK (jsonb_typeof(settings_snapshot) = 'object'),
            CONSTRAINT ck_loyalty_transactions_request_hash CHECK (request_hash ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_loyalty_transactions_type CHECK (
                (transaction_type = 'EARN' AND points_delta >= 0 AND reversed_transaction_id IS NULL
                AND reversal_reason IS NULL) OR (transaction_type = 'REVERSAL' AND points_delta <= 0
                AND reversed_transaction_id IS NOT NULL AND reversal_reason IS NOT NULL
                AND reversal_reason ~ '[^[:space:]]' AND char_length(reversal_reason) <= 500)
            )
        )
    """)
    op.create_index(
        "ix_loyalty_transactions_merchant_created",
        "loyalty_transactions",
        ["merchant_id", "created_at", "id"],
    )
    for name, column in (
        ("customer", "customer_id"),
        ("branch", "branch_id"),
        ("type", "transaction_type"),
    ):
        op.create_index(
            f"ix_loyalty_transactions_{name}_created",
            "loyalty_transactions",
            ["merchant_id", column, "created_at", "id"],
        )
    op.execute("""
        CREATE FUNCTION loyalty_validate_reversal() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM loyalty_transactions AS original
                WHERE original.id = NEW.reversed_transaction_id AND original.merchant_id = NEW.merchant_id
                AND original.customer_id = NEW.customer_id AND original.transaction_type = 'EARN'
                AND original.points_delta = -NEW.points_delta AND original.currency = NEW.currency
                AND original.purchase_amount IS NOT DISTINCT FROM NEW.purchase_amount
                AND original.settings_snapshot = NEW.settings_snapshot
            ) THEN
                RAISE EXCEPTION 'Reversal must match its original earning' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER loyalty_transactions_validate_reversal BEFORE INSERT ON loyalty_transactions
        FOR EACH ROW WHEN (NEW.transaction_type = 'REVERSAL') EXECUTE FUNCTION loyalty_validate_reversal()
    """)
    op.execute("""
        CREATE FUNCTION loyalty_keep_transaction() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Loyalty transactions are immutable' USING ERRCODE = '23514';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER loyalty_transactions_keep_history BEFORE UPDATE OR DELETE OR TRUNCATE ON loyalty_transactions
        FOR EACH STATEMENT EXECUTE FUNCTION loyalty_keep_transaction()
    """)
    op.drop_constraint("ck_permissions_code", "permissions", type_="check")
    op.create_check_constraint(
        "ck_permissions_code",
        "permissions",
        "code ~ '^[a-z][a-z0-9_]*([.][a-z][a-z0-9_]*)+$'",
    )
    op.execute("""
        INSERT INTO permissions (id, code, name, description) VALUES
        ('e2107784-d14c-47f6-9dc9-6cf921955706', 'loyalty.earn', 'Earn loyalty points',
         'Preview and record customer point earnings.'),
        ('e2107784-d14c-47f6-9dc9-6cf921955707', 'loyalty.reverse', 'Reverse loyalty earnings',
         'Reverse an eligible earning transaction.'),
        ('e2107784-d14c-47f6-9dc9-6cf921955708', 'loyalty.transactions.view', 'View loyalty transactions',
         'Read branch loyalty history.')
    """)


def downgrade() -> None:
    # Prevent concurrent writes between the data check and removal of schema objects.
    op.execute(
        "LOCK TABLE merchants, customers, loyalty_settings, loyalty_transactions IN ACCESS EXCLUSIVE MODE"
    )
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM customers) OR EXISTS (SELECT 1 FROM loyalty_transactions)
                OR EXISTS (SELECT 1 FROM loyalty_settings WHERE version > 1)
                OR EXISTS (SELECT 1 FROM user_permissions JOIN permissions ON permissions.id = permission_id
                           WHERE code IN ('loyalty.earn', 'loyalty.reverse', 'loyalty.transactions.view')) THEN
                RAISE EXCEPTION 'Loyalty downgrade would discard customer codes, settings, history, or grants';
            END IF;
        END;
        $$
    """)
    op.execute(
        "DELETE FROM permissions WHERE code IN ('loyalty.earn', 'loyalty.reverse', 'loyalty.transactions.view')"
    )
    op.drop_constraint("ck_permissions_code", "permissions", type_="check")
    op.create_check_constraint(
        "ck_permissions_code",
        "permissions",
        "code ~ '^[a-z][a-z0-9_]*[.][a-z][a-z0-9_]*$'",
    )
    op.drop_table("loyalty_transactions")
    op.execute("DROP FUNCTION loyalty_keep_transaction()")
    op.execute("DROP FUNCTION loyalty_validate_reversal()")
    op.execute("DROP TRIGGER merchants_provision_loyalty ON merchants")
    op.execute("DROP FUNCTION loyalty_provision_settings()")
    op.drop_table("loyalty_settings")
    op.execute(
        "DROP TYPE loyalty_transaction_type, loyalty_rounding_mode, loyalty_earning_mode"
    )
    op.execute("DROP TRIGGER customers_keep_loyalty_code ON customers")
    op.execute("DROP FUNCTION loyalty_keep_customer_code()")
    op.drop_constraint("uq_customers_merchant_id_id", "customers", type_="unique")
    op.drop_column("customers", "loyalty_code")
    op.drop_column("customers", "points_balance")

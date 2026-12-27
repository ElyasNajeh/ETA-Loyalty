"""Add subscription periods, branch coverage and confirmed manual payments."""

from alembic import op

revision = "0010_subscriptions"
down_revision = "0009_wallet_marketing"
branch_labels = None
depends_on = None


def _execute_batch(sql: str) -> None:
    for statement in sql.split("\n        -- next\n"):
        op.execute(statement)


def _branch_queue_function(*, with_coverage: bool) -> None:
    coverage = """
        EXISTS (SELECT 1 FROM subscriptions s JOIN subscription_branches b ON b.subscription_id = s.id
                WHERE s.merchant_id = loc.merchant_id AND b.branch_id = loc.id
                AND tstzrange(s.starts_at, s.expires_at, '[)') @> statement_timestamp())
    """
    eligibility = (
        "IF NOT " + coverage.replace("loc.", "changed.") + " THEN RETURN NULL; END IF;"
        if with_coverage
        else ""
    )
    rank_filter = "AND " + coverage if with_coverage else ""
    op.execute(f"""
        CREATE OR REPLACE FUNCTION wallet_branch_locations_changed() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            changed branches%ROWTYPE;
            old_visible boolean := false;
            new_visible boolean := false;
            google_changed boolean;
        BEGIN
            IF TG_OP <> 'INSERT' THEN
                old_visible := OLD.is_active AND OLD.proximity_enabled;
                changed := OLD;
            END IF;
            IF TG_OP <> 'DELETE' THEN
                new_visible := NEW.is_active AND NEW.proximity_enabled;
                changed := NEW;
            END IF;
            IF NOT (old_visible OR new_visible) THEN RETURN NULL; END IF;
            google_changed := old_visible IS DISTINCT FROM new_visible;
            IF TG_OP = 'UPDATE' THEN
                google_changed := google_changed
                    OR ROW(OLD.latitude, OLD.longitude) IS DISTINCT FROM ROW(NEW.latitude, NEW.longitude);
            END IF;
            IF NOT google_changed AND ROW(OLD.proximity_radius, OLD.proximity_message)
                IS NOT DISTINCT FROM ROW(NEW.proximity_radius, NEW.proximity_message) THEN RETURN NULL; END IF;
            IF NOT EXISTS (SELECT 1 FROM merchants WHERE id = changed.merchant_id AND is_active) THEN RETURN NULL; END IF;
            {eligibility}
            IF EXISTS (
                SELECT 1 FROM branches AS loc
                WHERE loc.merchant_id = changed.merchant_id AND loc.is_active AND loc.proximity_enabled
                    AND (loc.created_at, loc.id) < (changed.created_at, changed.id)
                    {rank_filter}
                OFFSET 9 LIMIT 1
            ) THEN RETURN NULL; END IF;
            PERFORM wallet_queue_updates(changed.merchant_id, NULL, true);
            IF google_changed THEN PERFORM wallet_queue_google(changed.merchant_id, NULL, true, false); END IF;
            RETURN NULL;
        END $$
    """)


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    op.execute("CREATE TYPE subscription_plan AS ENUM ('TRIAL','SEMI_ANNUAL','ANNUAL')")
    op.execute(
        "CREATE TYPE subscription_payment_type AS ENUM ('NEW_SUBSCRIPTION','RENEWAL','BRANCH_UPGRADE')"
    )
    op.execute(
        "CREATE TYPE subscription_payment_method AS ENUM ('CASH','BANK_TRANSFER')"
    )
    _execute_batch("""
        CREATE TABLE subscription_settings (
            id integer PRIMARY KEY,
            annual_base_price numeric(12,2) NOT NULL,
            semiannual_base_price numeric(12,2) NOT NULL,
            annual_extra_branch_price numeric(12,2) NOT NULL,
            semiannual_extra_branch_price numeric(12,2) NOT NULL,
            auto_pricing_max_branches integer NOT NULL,
            default_trial_days integer NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            CONSTRAINT ck_subscription_settings_singleton CHECK (id = 1),
            CONSTRAINT ck_subscription_settings_prices CHECK (
                annual_base_price BETWEEN 0.01 AND 9999999999.99
                AND semiannual_base_price BETWEEN 0.01 AND 9999999999.99
                AND annual_extra_branch_price BETWEEN 0.01 AND 9999999999.99
                AND semiannual_extra_branch_price BETWEEN 0.01 AND 9999999999.99),
            CONSTRAINT ck_subscription_settings_limits CHECK (
                auto_pricing_max_branches > 0 AND default_trial_days BETWEEN 1 AND 365)
        );
        -- next
        INSERT INTO subscription_settings VALUES (1, 400, 250, 200, 150, 5, 14, clock_timestamp());
        -- next
        CREATE TABLE subscriptions (
            id uuid PRIMARY KEY,
            merchant_id uuid NOT NULL REFERENCES merchants(id) ON DELETE RESTRICT,
            subscription_type subscription_plan NOT NULL,
            starts_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL,
            branch_count integer NOT NULL,
            original_price numeric(12,2),
            final_price numeric(12,2) NOT NULL,
            pricing_snapshot jsonb NOT NULL,
            created_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            expiration_processed_at timestamptz,
            CONSTRAINT uq_subscriptions_merchant_id UNIQUE (merchant_id, id),
            CONSTRAINT ck_subscriptions_dates_branches CHECK (
                isfinite(starts_at) AND isfinite(expires_at) AND starts_at < expires_at AND branch_count > 0),
            CONSTRAINT ck_subscriptions_prices CHECK (
                (subscription_type = 'TRIAL' AND final_price = 0 AND original_price IS NOT DISTINCT FROM 0) OR
                (subscription_type <> 'TRIAL' AND final_price BETWEEN 0.01 AND 9999999999.99
                 AND (original_price IS NULL OR original_price BETWEEN 0.01 AND 9999999999.99))),
            CONSTRAINT ck_subscriptions_price_snapshot CHECK (jsonb_typeof(pricing_snapshot) = 'object'),
            CONSTRAINT ex_subscriptions_merchant_period EXCLUDE USING gist
                (merchant_id WITH =, tstzrange(starts_at, expires_at, '[)') WITH &&)
        );
        -- next
        CREATE INDEX ix_subscriptions_merchant_start ON subscriptions (merchant_id, starts_at, id);
        -- next
        CREATE INDEX ix_subscriptions_due ON subscriptions (expires_at, id) WHERE expiration_processed_at IS NULL;
        -- next
        CREATE TABLE subscription_branches (
            subscription_id uuid NOT NULL,
            branch_id uuid NOT NULL,
            merchant_id uuid NOT NULL,
            PRIMARY KEY (subscription_id, branch_id),
            CONSTRAINT fk_subscription_branches_period FOREIGN KEY (merchant_id, subscription_id)
                REFERENCES subscriptions (merchant_id, id) ON DELETE RESTRICT,
            CONSTRAINT fk_subscription_branches_branch FOREIGN KEY (merchant_id, branch_id)
                REFERENCES branches (merchant_id, id) ON DELETE RESTRICT
        );
        -- next
        CREATE TABLE subscription_payments (
            id uuid PRIMARY KEY,
            merchant_id uuid NOT NULL,
            subscription_id uuid NOT NULL,
            branch_id uuid,
            payment_type subscription_payment_type NOT NULL,
            payment_method subscription_payment_method NOT NULL,
            original_amount numeric(12,2),
            amount numeric(12,2) NOT NULL,
            paid_at timestamptz NOT NULL,
            notes text,
            recorded_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            idempotency_key uuid NOT NULL UNIQUE,
            request_fingerprint varchar(64) NOT NULL,
            pricing_snapshot jsonb NOT NULL,
            CONSTRAINT fk_subscription_payments_period FOREIGN KEY (merchant_id, subscription_id)
                REFERENCES subscriptions (merchant_id, id) ON DELETE RESTRICT,
            CONSTRAINT fk_subscription_payments_coverage FOREIGN KEY (subscription_id, branch_id)
                REFERENCES subscription_branches (subscription_id, branch_id) ON DELETE RESTRICT,
            CONSTRAINT ck_subscription_payments_branch CHECK ((payment_type = 'BRANCH_UPGRADE') = (branch_id IS NOT NULL)),
            CONSTRAINT ck_subscription_payments_amount CHECK ((amount BETWEEN 0.01 AND 9999999999.99
                OR (amount = 0 AND payment_type = 'BRANCH_UPGRADE' AND original_amount IS NOT DISTINCT FROM 0))
                AND (original_amount IS NULL OR original_amount BETWEEN 0 AND 9999999999.99) AND isfinite(paid_at)),
            CONSTRAINT ck_subscription_payments_price_snapshot CHECK (jsonb_typeof(pricing_snapshot) = 'object')
        );
        -- next
        CREATE UNIQUE INDEX uq_subscription_payments_period ON subscription_payments (subscription_id) WHERE branch_id IS NULL;
        -- next
        CREATE UNIQUE INDEX uq_subscription_payments_upgrade ON subscription_payments (subscription_id, branch_id) WHERE branch_id IS NOT NULL;
        -- next
        CREATE INDEX ix_subscription_payments_merchant_date ON subscription_payments (merchant_id, paid_at, id);
        -- next
        CREATE INDEX ix_subscription_payments_date ON subscription_payments (paid_at, id);
    """)
    _execute_batch("""
        CREATE FUNCTION subscription_protect_history() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' OR TG_TABLE_NAME <> 'subscriptions' THEN
                RAISE EXCEPTION 'Subscription history is immutable.' USING ERRCODE = '23514';
            END IF;
            IF ROW(NEW.id, NEW.merchant_id, NEW.subscription_type, NEW.starts_at, NEW.original_price,
                   NEW.final_price, NEW.pricing_snapshot, NEW.created_by, NEW.created_at)
               IS DISTINCT FROM ROW(OLD.id, OLD.merchant_id, OLD.subscription_type, OLD.starts_at, OLD.original_price,
                   OLD.final_price, OLD.pricing_snapshot, OLD.created_by, OLD.created_at)
               OR (OLD.subscription_type <> 'TRIAL' AND OLD.expires_at <> NEW.expires_at)
               OR (OLD.expiration_processed_at IS NOT NULL AND NEW.expiration_processed_at IS DISTINCT FROM OLD.expiration_processed_at)
               OR NEW.branch_count < OLD.branch_count THEN
                RAISE EXCEPTION 'Subscription history is immutable.' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;
        -- next
        CREATE TRIGGER subscriptions_history BEFORE UPDATE OR DELETE ON subscriptions
            FOR EACH ROW EXECUTE FUNCTION subscription_protect_history();
        -- next
        CREATE TRIGGER subscription_payments_history BEFORE UPDATE OR DELETE ON subscription_payments
            FOR EACH ROW EXECUTE FUNCTION subscription_protect_history();
        -- next
        CREATE TRIGGER subscription_branches_history BEFORE UPDATE OR DELETE ON subscription_branches
            FOR EACH ROW EXECUTE FUNCTION subscription_protect_history();
        -- next
        CREATE TRIGGER subscription_settings_singleton BEFORE DELETE ON subscription_settings
            FOR EACH ROW EXECUTE FUNCTION subscription_protect_history();
        -- next
        CREATE FUNCTION subscription_check_coverage() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM (SELECT DISTINCT subscription_id FROM new_coverage) changed
                JOIN subscriptions s ON s.id = changed.subscription_id
                WHERE s.branch_count < (SELECT count(*) FROM subscription_branches b WHERE b.subscription_id = s.id)
            ) THEN RAISE EXCEPTION 'Subscription branch count exceeded.' USING ERRCODE = '23514'; END IF;
            RETURN NULL;
        END $$;
        -- next
        CREATE TRIGGER subscription_coverage_count AFTER INSERT ON subscription_branches
            REFERENCING NEW TABLE AS new_coverage FOR EACH STATEMENT EXECUTE FUNCTION subscription_check_coverage();
        -- next
        CREATE FUNCTION subscription_check_period() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE period subscriptions%ROWTYPE;
        BEGIN
            SELECT * INTO STRICT period FROM subscriptions WHERE id = NEW.id;
            IF period.branch_count <> (SELECT count(*) FROM subscription_branches WHERE subscription_id = period.id) THEN
                RAISE EXCEPTION 'Subscription coverage is incomplete.' USING ERRCODE = '23514';
            END IF;
            IF period.subscription_type <> 'TRIAL' AND NOT EXISTS (
                SELECT 1 FROM subscription_payments WHERE subscription_id = period.id AND branch_id IS NULL
                    AND amount = period.final_price AND original_amount IS NOT DISTINCT FROM period.original_price
            ) THEN RAISE EXCEPTION 'Paid subscription requires a matching confirmed payment.' USING ERRCODE = '23514'; END IF;
            RETURN NULL;
        END $$;
        -- next
        CREATE CONSTRAINT TRIGGER subscription_period_complete AFTER INSERT OR UPDATE OF branch_count ON subscriptions
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION subscription_check_period();
        -- next
        CREATE FUNCTION subscription_check_payment() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF EXISTS (SELECT 1 FROM subscriptions WHERE id = NEW.subscription_id AND subscription_type = 'TRIAL') THEN
                RAISE EXCEPTION 'Trial subscriptions cannot receive payments.' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;
        -- next
        CREATE TRIGGER subscription_payment_type_check BEFORE INSERT ON subscription_payments
            FOR EACH ROW EXECUTE FUNCTION subscription_check_payment();
    """)
    _branch_queue_function(with_coverage=True)
    # Refresh old passes and remove Google locations when existing merchants become inactive.
    op.execute(
        "SELECT wallet_queue_updates(merchant_id, NULL, true) FROM (SELECT DISTINCT merchant_id FROM apple_wallet_passes) existing"
    )
    op.execute(
        "SELECT wallet_queue_google(merchant_id, NULL, true, false) FROM "
        "(SELECT DISTINCT merchant_id FROM branches WHERE is_active AND proximity_enabled) configured"
    )


def downgrade() -> None:
    _branch_queue_function(with_coverage=False)
    _execute_batch("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM subscriptions) OR EXISTS (
                SELECT 1 FROM subscription_settings WHERE
                (annual_base_price, semiannual_base_price, annual_extra_branch_price, semiannual_extra_branch_price,
                 auto_pricing_max_branches, default_trial_days) IS DISTINCT FROM (400, 250, 200, 150, 5, 14)
            ) THEN RAISE EXCEPTION 'Subscriptions downgrade would discard history or changed settings.'; END IF;
        END $$;
        -- next
        SELECT wallet_queue_updates(merchant_id, NULL, true) FROM (SELECT DISTINCT merchant_id FROM apple_wallet_passes) existing;
        -- next
        SELECT wallet_queue_google(merchant_id, NULL, true, false)
        FROM (SELECT DISTINCT merchant_id FROM branches WHERE is_active AND proximity_enabled) AS configured;
        -- next
        DROP TABLE subscription_payments, subscription_branches, subscriptions, subscription_settings;
        -- next
        DROP FUNCTION subscription_protect_history(), subscription_check_period(), subscription_check_payment(), subscription_check_coverage();
        -- next
        DROP TYPE subscription_plan, subscription_payment_type, subscription_payment_method;
    """)

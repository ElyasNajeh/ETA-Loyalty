"""Add branch Wallet relevance and durable marketing campaign records."""

from alembic import op

revision = "0009_wallet_marketing"
down_revision = "0008_google_wallet"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_audit_logs_actor", "audit_logs", type_="check")
    op.create_check_constraint(
        "ck_audit_logs_actor",
        "audit_logs",
        "actor_user_id IS NOT NULL OR action = 'customer.recovery_consumed' OR "
        "(entity_type = 'marketing_campaign' AND merchant_id IS NOT NULL AND "
        "action IN ('marketing.campaign_started', 'marketing.campaign_blocked'))",
    )
    op.execute("""
        ALTER TABLE merchants ADD COLUMN marketing_enabled boolean NOT NULL DEFAULT true,
            ADD COLUMN marketing_daily_limit integer NOT NULL DEFAULT 3,
            ADD CONSTRAINT ck_merchants_marketing_daily_limit CHECK (marketing_daily_limit > 0)
    """)
    op.execute("""
        ALTER TABLE branches DROP CONSTRAINT ck_branches_proximity_complete,
            ALTER COLUMN proximity_radius SET DEFAULT 100,
            ADD CONSTRAINT ck_branches_proximity_complete
                CHECK (NOT proximity_enabled OR (latitude IS NOT NULL AND longitude IS NOT NULL))
    """)
    op.execute("""
        CREATE INDEX ix_branches_wallet_locations ON branches (merchant_id, created_at, id)
        WHERE is_active AND proximity_enabled
    """)
    op.execute(
        "CREATE TYPE marketing_target_type AS ENUM ('ALL_CUSTOMERS', 'BY_BRANCH', 'SELECTED_CUSTOMERS')"
    )
    op.execute(
        "CREATE TYPE marketing_campaign_status AS ENUM ('DRAFT', 'SCHEDULED', 'SENDING', 'COMPLETED', 'FAILED', 'CANCELLED')"
    )
    op.execute(
        "CREATE TYPE marketing_recipient_status AS ENUM ('PENDING', 'PROCESSING', 'ACCEPTED', 'FAILED', 'SKIPPED')"
    )
    op.execute("""
        CREATE TABLE marketing_campaigns (
            id uuid PRIMARY KEY,
            merchant_id uuid NOT NULL REFERENCES merchants(id) ON DELETE RESTRICT,
            created_by_user_id uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            title varchar(80) NOT NULL,
            message text NOT NULL,
            link varchar(500),
            target_type marketing_target_type NOT NULL,
            target_branch_id uuid,
            status marketing_campaign_status NOT NULL DEFAULT 'DRAFT',
            execution_key uuid,
            scheduled_at timestamptz,
            started_at timestamptz,
            completed_at timestamptz,
            last_error varchar(64),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_marketing_campaign_merchant_id UNIQUE (merchant_id, id),
            CONSTRAINT uq_marketing_execution_key UNIQUE (merchant_id, execution_key),
            CONSTRAINT fk_marketing_campaign_branch FOREIGN KEY (merchant_id, target_branch_id)
                REFERENCES branches(merchant_id, id) ON DELETE RESTRICT,
            CONSTRAINT ck_marketing_campaign_target CHECK ((target_type = 'BY_BRANCH') = (target_branch_id IS NOT NULL)),
            CONSTRAINT ck_marketing_campaign_content CHECK (btrim(title) <> '' AND btrim(message) <> '' AND length(message) <= 500),
            CONSTRAINT ck_marketing_campaign_link CHECK (link ~ '^https://[^[:space:]]+$'),
            CONSTRAINT ck_marketing_campaign_state CHECK (
                (status = 'DRAFT' AND execution_key IS NULL AND scheduled_at IS NULL AND started_at IS NULL AND completed_at IS NULL)
                OR (status = 'SCHEDULED' AND execution_key IS NOT NULL AND started_at IS NULL AND completed_at IS NULL)
                OR (status = 'SENDING' AND execution_key IS NOT NULL AND started_at IS NOT NULL AND completed_at IS NULL)
                OR (status = 'COMPLETED' AND execution_key IS NOT NULL AND started_at IS NOT NULL AND completed_at >= started_at
                    AND completed_at IS NOT NULL)
                OR (status = 'FAILED' AND execution_key IS NOT NULL AND completed_at IS NOT NULL
                    AND (started_at IS NULL OR completed_at >= started_at))
                OR (status = 'CANCELLED' AND started_at IS NULL AND completed_at IS NOT NULL)
            )
        )
    """)
    op.execute(
        "CREATE INDEX ix_marketing_campaign_history ON marketing_campaigns (merchant_id, created_at, id)"
    )
    op.execute(
        "CREATE INDEX ix_marketing_campaign_quota ON marketing_campaigns (merchant_id, started_at) WHERE started_at IS NOT NULL"
    )
    op.execute("""
        CREATE INDEX ix_marketing_campaign_due ON marketing_campaigns (coalesce(scheduled_at, updated_at), id)
        WHERE status = 'SCHEDULED'
    """)
    op.execute(
        "CREATE INDEX ix_marketing_campaign_sending ON marketing_campaigns (id) WHERE status = 'SENDING'"
    )
    op.execute("""
        CREATE TABLE marketing_campaign_recipients (
            campaign_id uuid NOT NULL,
            merchant_id uuid NOT NULL,
            customer_id uuid NOT NULL,
            google_status marketing_recipient_status,
            attempt_count integer NOT NULL DEFAULT 0,
            next_attempt_at timestamptz,
            accepted_at timestamptz,
            last_error varchar(64),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (campaign_id, customer_id),
            CONSTRAINT fk_marketing_recipient_campaign FOREIGN KEY (merchant_id, campaign_id)
                REFERENCES marketing_campaigns(merchant_id, id) ON DELETE RESTRICT,
            CONSTRAINT fk_marketing_recipient_customer FOREIGN KEY (merchant_id, customer_id)
                REFERENCES customers(merchant_id, id) ON DELETE RESTRICT,
            CONSTRAINT ck_marketing_recipient_attempts CHECK (attempt_count >= 0),
            CONSTRAINT ck_marketing_recipient_acceptance CHECK (coalesce(google_status = 'ACCEPTED', false) = (accepted_at IS NOT NULL)),
            CONSTRAINT ck_marketing_recipient_claim CHECK (
                google_status <> 'PROCESSING' OR (attempt_count > 0 AND next_attempt_at IS NOT NULL)
            )
        )
    """)
    op.execute(
        "CREATE INDEX ix_marketing_recipient_customer ON marketing_campaign_recipients (merchant_id, customer_id)"
    )
    op.execute("""
        CREATE INDEX ix_marketing_recipient_due ON marketing_campaign_recipients (next_attempt_at, campaign_id, customer_id)
        WHERE google_status IN ('PENDING', 'PROCESSING')
    """)
    op.execute("""
        CREATE FUNCTION marketing_protect_history() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.status IN ('COMPLETED', 'FAILED', 'CANCELLED') OR
                (TG_OP = 'DELETE' AND OLD.status = 'SENDING') THEN
                RAISE EXCEPTION 'Marketing campaign history is immutable' USING ERRCODE = '23514';
            END IF;
            IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
            IF OLD.status = 'SENDING' AND (
                NEW.status NOT IN ('SENDING', 'COMPLETED', 'FAILED')
                OR ROW(OLD.id, OLD.merchant_id, OLD.created_by_user_id, OLD.title, OLD.message, OLD.link,
                       OLD.target_type, OLD.target_branch_id, OLD.execution_key, OLD.scheduled_at, OLD.started_at, OLD.created_at)
                IS DISTINCT FROM
                   ROW(NEW.id, NEW.merchant_id, NEW.created_by_user_id, NEW.title, NEW.message, NEW.link,
                       NEW.target_type, NEW.target_branch_id, NEW.execution_key, NEW.scheduled_at, NEW.started_at, NEW.created_at)
            ) THEN
                RAISE EXCEPTION 'A sending marketing campaign cannot be edited' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER marketing_campaign_history BEFORE UPDATE OR DELETE ON marketing_campaigns
        FOR EACH ROW EXECUTE FUNCTION marketing_protect_history()
    """)
    op.execute("""
        CREATE FUNCTION wallet_branch_locations_changed() RETURNS trigger LANGUAGE plpgsql AS $$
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
            IF NOT google_changed AND
                ROW(OLD.proximity_radius, OLD.proximity_message) IS NOT DISTINCT FROM
                ROW(NEW.proximity_radius, NEW.proximity_message) THEN RETURN NULL;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM merchants WHERE id = changed.merchant_id AND is_active) THEN
                RETURN NULL;
            END IF;
            IF EXISTS (
                SELECT 1 FROM branches
                WHERE merchant_id = changed.merchant_id AND is_active AND proximity_enabled
                    AND (created_at, id) < (changed.created_at, changed.id)
                OFFSET 9 LIMIT 1
            ) THEN RETURN NULL;
            END IF;
            PERFORM wallet_queue_updates(changed.merchant_id, NULL, true);
            IF google_changed THEN PERFORM wallet_queue_google(changed.merchant_id, NULL, true, false); END IF;
            RETURN NULL;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER wallet_branch_locations
        AFTER INSERT OR DELETE OR UPDATE OF is_active, proximity_enabled, latitude, longitude, proximity_radius, proximity_message
        ON branches FOR EACH ROW EXECUTE FUNCTION wallet_branch_locations_changed()
    """)
    op.execute("""
        CREATE FUNCTION wallet_google_merchant_locations_changed() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF EXISTS (SELECT 1 FROM branches WHERE merchant_id = NEW.id AND is_active AND proximity_enabled)
            THEN PERFORM wallet_queue_google(NEW.id, NULL, true, false); END IF;
            RETURN NULL;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER wallet_z_google_merchant_locations AFTER UPDATE OF is_active ON merchants
        FOR EACH ROW WHEN (OLD.is_active IS DISTINCT FROM NEW.is_active)
        EXECUTE FUNCTION wallet_google_merchant_locations_changed()
    """)
    op.execute("""
        SELECT wallet_queue_updates(merchant_id, NULL, true), wallet_queue_google(merchant_id, NULL, true, false)
        FROM (SELECT DISTINCT branch.merchant_id FROM branches branch JOIN merchants merchant ON merchant.id = branch.merchant_id
              WHERE branch.is_active AND branch.proximity_enabled AND merchant.is_active) AS configured
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM marketing_campaigns) OR EXISTS (
                SELECT 1 FROM audit_logs WHERE actor_user_id IS NULL AND entity_type = 'marketing_campaign'
            ) OR EXISTS (
                SELECT 1 FROM merchants WHERE NOT marketing_enabled OR marketing_daily_limit <> 3
            ) THEN RAISE EXCEPTION 'Wallet marketing downgrade would discard campaign history or policies.'; END IF;
            IF EXISTS (SELECT 1 FROM branches WHERE proximity_enabled AND (
                proximity_radius IS NULL OR proximity_message IS NULL OR btrim(proximity_message) = ''
            )) THEN RAISE EXCEPTION 'Previous proximity schema requires an explicit radius and message.'; END IF;
        END $$;
    """)
    # Issue another revision before removing location fields from pass generation.
    op.execute("""
        SELECT wallet_queue_updates(merchant_id, NULL, true), wallet_queue_google(merchant_id, NULL, true, false)
        FROM (SELECT DISTINCT merchant_id FROM branches WHERE is_active AND proximity_enabled) AS configured
    """)
    op.execute("DROP TRIGGER wallet_z_google_merchant_locations ON merchants")
    op.execute("DROP TRIGGER wallet_branch_locations ON branches")
    op.execute(
        "DROP FUNCTION wallet_google_merchant_locations_changed(), wallet_branch_locations_changed()"
    )
    op.execute("DROP TABLE marketing_campaign_recipients, marketing_campaigns")
    op.execute("DROP FUNCTION marketing_protect_history()")
    op.execute(
        "DROP TYPE marketing_recipient_status, marketing_campaign_status, marketing_target_type"
    )
    op.execute("DROP INDEX ix_branches_wallet_locations")
    op.execute("""
        ALTER TABLE branches DROP CONSTRAINT ck_branches_proximity_complete, ALTER COLUMN proximity_radius DROP DEFAULT,
            ADD CONSTRAINT ck_branches_proximity_complete CHECK (
                NOT proximity_enabled OR (latitude IS NOT NULL AND longitude IS NOT NULL
                AND proximity_radius IS NOT NULL AND proximity_message IS NOT NULL AND btrim(proximity_message) <> '')
            )
    """)
    op.execute(
        "ALTER TABLE merchants DROP COLUMN marketing_enabled, DROP COLUMN marketing_daily_limit"
    )
    op.drop_constraint("ck_audit_logs_actor", "audit_logs", type_="check")
    op.create_check_constraint(
        "ck_audit_logs_actor",
        "audit_logs",
        "actor_user_id IS NOT NULL OR action = 'customer.recovery_consumed'",
    )

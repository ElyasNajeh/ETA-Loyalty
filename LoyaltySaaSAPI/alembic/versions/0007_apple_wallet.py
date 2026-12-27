"""Add merchant card designs and Apple Wallet passes, registrations, and update jobs."""

from alembic import op

revision = "0007_apple_wallet"
down_revision = "0006_rewards_redemption"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX ix_rewards_public_created ON rewards (merchant_id, created_at, id) WHERE is_active"
    )
    op.execute(
        "CREATE INDEX ix_rewards_public_image ON rewards (merchant_id, image_path) WHERE is_active AND image_path IS NOT NULL"
    )
    op.execute(
        "ALTER TABLE merchants ADD COLUMN customer_proof_version bigint NOT NULL DEFAULT 0"
    )
    op.execute("CREATE SEQUENCE wallet_update_tag_seq AS bigint CACHE 1")
    op.execute("""
        CREATE FUNCTION wallet_next_update_tag() RETURNS bigint LANGUAGE plpgsql AS $$
        BEGIN
            -- Sequence tags become visible in commit order, even across merchants.
            PERFORM pg_advisory_xact_lock(178128391, 2);
            RETURN nextval('wallet_update_tag_seq');
        END;
        $$
    """)
    op.execute("""
        CREATE TABLE card_designs (
            merchant_id uuid PRIMARY KEY REFERENCES merchants(id) ON DELETE RESTRICT,
            card_title varchar(80) NOT NULL CONSTRAINT ck_card_designs_title CHECK (card_title ~ '[^[:space:]]'),
            background_color varchar(7) NOT NULL DEFAULT '#172033',
            foreground_color varchar(7) NOT NULL DEFAULT '#FFFFFF',
            label_color varchar(7) NOT NULL DEFAULT '#D0DBF0',
            strip_image_path varchar(36) CONSTRAINT ck_card_designs_strip CHECK (strip_image_path ~ '^[0-9a-f]{32}[.]png$'),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_card_designs_colors CHECK (
                background_color ~ '^#[0-9A-Fa-f]{6}$' AND foreground_color ~ '^#[0-9A-Fa-f]{6}$'
                AND label_color ~ '^#[0-9A-Fa-f]{6}$'
            )
        )
    """)
    op.execute("""
        CREATE FUNCTION wallet_default_title(merchant_name text) RETURNS text
        LANGUAGE sql IMMUTABLE STRICT AS $$
            SELECT coalesce(nullif(left(btrim(regexp_replace(merchant_name, '[[:space:][:cntrl:]]+', ' ', 'g')), 75), ''),
                            'Loyalty') || ' Card';
        $$
    """)
    op.execute(
        "INSERT INTO card_designs (merchant_id, card_title) SELECT id, left(wallet_default_title(name), 80) FROM merchants"
    )
    op.execute("""
        CREATE TABLE apple_wallet_passes (
            id uuid PRIMARY KEY,
            merchant_id uuid NOT NULL,
            customer_id uuid NOT NULL,
            serial_number varchar(32) NOT NULL UNIQUE,
            authentication_token varchar(256) NOT NULL,
            update_tag bigint NOT NULL DEFAULT wallet_next_update_tag(),
            http_revision_at timestamptz NOT NULL DEFAULT date_trunc('second', clock_timestamp()),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_wallet_passes_customer UNIQUE (merchant_id, customer_id),
            CONSTRAINT uq_wallet_passes_merchant_id UNIQUE (merchant_id, id),
            CONSTRAINT fk_wallet_passes_customer FOREIGN KEY (merchant_id, customer_id)
                REFERENCES customers(merchant_id, id) ON DELETE RESTRICT,
            CONSTRAINT ck_wallet_passes_serial CHECK (serial_number ~ '^[0-9a-f]{32}$'),
            CONSTRAINT ck_wallet_passes_tag CHECK (update_tag > 0)
        )
    """)
    op.execute("""
        CREATE TABLE apple_wallet_devices (
            id uuid PRIMARY KEY,
            device_library_identifier varchar(128) NOT NULL UNIQUE,
            push_token varchar(256) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            CONSTRAINT ck_wallet_devices_library_identifier CHECK (char_length(device_library_identifier) >= 1),
            CONSTRAINT ck_wallet_devices_push_token CHECK (
                push_token ~ '^[0-9a-f]+$' AND length(push_token) BETWEEN 2 AND 256 AND mod(length(push_token), 2) = 0
            )
        )
    """)
    op.execute("""
        CREATE TABLE apple_wallet_registrations (
            device_id uuid REFERENCES apple_wallet_devices(id) ON DELETE CASCADE,
            pass_id uuid REFERENCES apple_wallet_passes(id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (device_id, pass_id)
        )
    """)
    op.execute(
        "CREATE INDEX ix_wallet_registrations_pass ON apple_wallet_registrations (pass_id, device_id)"
    )
    op.execute(
        "CREATE TYPE wallet_job_status AS ENUM ('PENDING', 'PROCESSING', 'COMPLETED', 'FAILED')"
    )
    op.execute("""
        CREATE TABLE wallet_update_jobs (
            id uuid PRIMARY KEY,
            merchant_id uuid NOT NULL,
            pass_id uuid NOT NULL,
            status wallet_job_status NOT NULL DEFAULT 'PENDING',
            attempts integer NOT NULL DEFAULT 0,
            claimed_tag bigint,
            next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            last_error text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            CONSTRAINT fk_wallet_jobs_pass FOREIGN KEY (merchant_id, pass_id)
                REFERENCES apple_wallet_passes(merchant_id, id) ON DELETE RESTRICT,
            CONSTRAINT ck_wallet_jobs_attempts CHECK (attempts >= 0),
            CONSTRAINT ck_wallet_jobs_claim CHECK (
                (status = 'PROCESSING' AND claimed_tag IS NOT NULL AND attempts > 0) OR status <> 'PROCESSING'
            )
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_wallet_jobs_active_pass ON wallet_update_jobs (pass_id)
        WHERE status IN ('PENDING', 'PROCESSING')
    """)
    op.execute("""
        CREATE INDEX ix_wallet_jobs_due ON wallet_update_jobs (next_attempt_at, id)
        WHERE status IN ('PENDING', 'PROCESSING')
    """)
    op.execute(
        "CREATE INDEX ix_wallet_jobs_pass ON wallet_update_jobs (pass_id, merchant_id)"
    )
    op.execute("""
        CREATE INDEX ix_wallet_jobs_retention ON wallet_update_jobs (updated_at, id)
        WHERE status IN ('COMPLETED', 'FAILED')
    """)
    op.execute("""
        CREATE FUNCTION wallet_queue_updates(tenant uuid, customer uuid, content_changed boolean)
        RETURNS void LANGUAGE plpgsql AS $$
        DECLARE tag bigint;
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM apple_wallet_passes
                WHERE merchant_id = tenant AND (customer IS NULL OR customer_id = customer)
            ) THEN RETURN;
            END IF;
            tag := wallet_next_update_tag();
            WITH affected AS (
                UPDATE apple_wallet_passes AS pass
                SET update_tag = tag,
                    updated_at = CASE WHEN content_changed THEN clock_timestamp() ELSE pass.updated_at END,
                    http_revision_at = CASE WHEN content_changed THEN
                        greatest(pass.http_revision_at + interval '1 second', date_trunc('second', clock_timestamp()))
                        ELSE pass.http_revision_at END
                WHERE pass.merchant_id = tenant AND (customer IS NULL OR pass.customer_id = customer)
                    AND (content_changed OR pass.updated_at <> pass.created_at)
                RETURNING pass.id, pass.merchant_id
            )
            INSERT INTO wallet_update_jobs (id, merchant_id, pass_id)
            SELECT gen_random_uuid(), merchant_id, id FROM affected
            ON CONFLICT (pass_id) WHERE status IN ('PENDING', 'PROCESSING')
            DO UPDATE SET
                next_attempt_at = CASE WHEN wallet_update_jobs.status = 'PENDING' THEN clock_timestamp()
                                      ELSE wallet_update_jobs.next_attempt_at END,
                updated_at = clock_timestamp();
        END;
        $$
    """)
    op.execute("""
        CREATE FUNCTION wallet_initialize_design() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO card_designs (merchant_id, card_title) VALUES (NEW.id, left(wallet_default_title(NEW.name), 80));
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER wallet_default_design AFTER INSERT ON merchants
        FOR EACH ROW EXECUTE FUNCTION wallet_initialize_design()
    """)
    op.execute("""
        CREATE FUNCTION wallet_revoke_merchant_proofs() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            NEW.customer_proof_version := OLD.customer_proof_version + 1;
            UPDATE customer_recovery_tokens AS recovery SET revoked_at = clock_timestamp()
            FROM customers AS customer WHERE customer.merchant_id = OLD.id AND recovery.customer_id = customer.id
                AND recovery.revoked_at IS NULL AND recovery.used_at IS NULL AND recovery.expires_at > clock_timestamp();
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER wallet_revoke_merchant_proofs BEFORE UPDATE OF is_active ON merchants
        FOR EACH ROW WHEN (OLD.is_active AND NOT NEW.is_active) EXECUTE FUNCTION wallet_revoke_merchant_proofs()
    """)
    op.execute("""
        CREATE FUNCTION wallet_visible_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_TABLE_NAME = 'customers' THEN
                PERFORM wallet_queue_updates(NEW.merchant_id, NEW.id, true);
            ELSIF TG_TABLE_NAME = 'merchants' THEN
                PERFORM wallet_queue_updates(NEW.id, NULL, true);
            ELSE
                PERFORM wallet_queue_updates(NEW.merchant_id, NULL, true);
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER wallet_customer_change AFTER UPDATE OF full_name, points_balance, is_active ON customers
        FOR EACH ROW WHEN (ROW(OLD.full_name, OLD.points_balance, OLD.is_active)
            IS DISTINCT FROM ROW(NEW.full_name, NEW.points_balance, NEW.is_active))
        EXECUTE FUNCTION wallet_visible_change()
    """)
    op.execute("""
        CREATE TRIGGER wallet_merchant_change AFTER UPDATE OF name, slug, logo, phone, description, is_active ON merchants
        FOR EACH ROW WHEN (ROW(OLD.name, OLD.slug, OLD.logo, OLD.phone, OLD.description, OLD.is_active)
            IS DISTINCT FROM ROW(NEW.name, NEW.slug, NEW.logo, NEW.phone, NEW.description, NEW.is_active))
        EXECUTE FUNCTION wallet_visible_change()
    """)
    op.execute("""
        CREATE TRIGGER wallet_design_change AFTER UPDATE ON card_designs
        FOR EACH ROW WHEN (ROW(OLD.card_title, OLD.background_color, OLD.foreground_color, OLD.label_color, OLD.strip_image_path)
            IS DISTINCT FROM ROW(NEW.card_title, NEW.background_color, NEW.foreground_color, NEW.label_color, NEW.strip_image_path))
        EXECUTE FUNCTION wallet_visible_change()
    """)
    op.execute("""
        CREATE TRIGGER wallet_earning_change AFTER UPDATE ON loyalty_settings
        FOR EACH ROW WHEN (
            ROW(OLD.earning_mode, OLD.minimum_purchase_amount, OLD.maximum_points_per_transaction,
                CASE WHEN OLD.earning_mode <> 'MANUAL' THEN OLD.points_per_rule END,
                CASE WHEN OLD.earning_mode = 'PURCHASE_BASED' THEN OLD.purchase_amount_per_rule END,
                CASE WHEN OLD.earning_mode = 'PURCHASE_BASED' THEN OLD.rounding_mode END,
                CASE WHEN OLD.earning_mode = 'PURCHASE_BASED' OR OLD.minimum_purchase_amount > 0 THEN OLD.currency END)
            IS DISTINCT FROM
            ROW(NEW.earning_mode, NEW.minimum_purchase_amount, NEW.maximum_points_per_transaction,
                CASE WHEN NEW.earning_mode <> 'MANUAL' THEN NEW.points_per_rule END,
                CASE WHEN NEW.earning_mode = 'PURCHASE_BASED' THEN NEW.purchase_amount_per_rule END,
                CASE WHEN NEW.earning_mode = 'PURCHASE_BASED' THEN NEW.rounding_mode END,
                CASE WHEN NEW.earning_mode = 'PURCHASE_BASED' OR NEW.minimum_purchase_amount > 0 THEN NEW.currency END)
        )
        EXECUTE FUNCTION wallet_visible_change()
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM apple_wallet_passes)
                OR EXISTS (SELECT 1 FROM apple_wallet_devices)
                OR EXISTS (SELECT 1 FROM card_designs WHERE updated_at <> created_at)
                OR EXISTS (SELECT 1 FROM merchants WHERE customer_proof_version <> 0) THEN
                RAISE EXCEPTION 'Apple Wallet downgrade would discard pass, branding, or revocation data.';
            END IF;
        END $$
    """)
    op.execute("DROP TRIGGER wallet_earning_change ON loyalty_settings")
    op.execute("DROP TRIGGER wallet_design_change ON card_designs")
    op.execute("DROP TRIGGER wallet_merchant_change ON merchants")
    op.execute("DROP TRIGGER wallet_customer_change ON customers")
    op.execute("DROP TRIGGER wallet_revoke_merchant_proofs ON merchants")
    op.execute("DROP TRIGGER wallet_default_design ON merchants")
    op.execute(
        "DROP FUNCTION wallet_visible_change(), wallet_revoke_merchant_proofs(), wallet_initialize_design()"
    )
    op.execute(
        "DROP FUNCTION wallet_default_title(text), wallet_queue_updates(uuid, uuid, boolean)"
    )
    op.execute(
        "DROP TABLE wallet_update_jobs, apple_wallet_registrations, apple_wallet_devices, apple_wallet_passes, card_designs"
    )
    op.execute("DROP TYPE wallet_job_status")
    op.execute("DROP FUNCTION wallet_next_update_tag()")
    op.execute("DROP SEQUENCE wallet_update_tag_seq")
    op.execute("ALTER TABLE merchants DROP COLUMN customer_proof_version")
    op.execute("DROP INDEX ix_rewards_public_created, ix_rewards_public_image")

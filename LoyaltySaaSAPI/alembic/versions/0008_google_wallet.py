"""Add Google Wallet identities and extend the shared Wallet queue."""

from alembic import op

revision = "0008_google_wallet"
down_revision = "0007_apple_wallet"
branch_labels = None
depends_on = None

_APPLE_TRIGGER = """
    CREATE OR REPLACE FUNCTION wallet_visible_change() RETURNS trigger LANGUAGE plpgsql AS $$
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
"""


def upgrade() -> None:
    op.execute("""
        CREATE TABLE google_wallet_classes (
            id uuid PRIMARY KEY,
            merchant_id uuid NOT NULL UNIQUE REFERENCES merchants(id) ON DELETE RESTRICT,
            class_id varchar(80) NOT NULL UNIQUE CONSTRAINT ck_google_class_id CHECK (class_id ~ '^[0-9]+[.]class-[0-9a-f]{32}$'),
            update_tag bigint NOT NULL DEFAULT 1,
            synced_tag bigint,
            review_status varchar(24),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_google_classes_merchant_id UNIQUE (merchant_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE google_wallet_objects (
            id uuid PRIMARY KEY,
            merchant_id uuid NOT NULL REFERENCES google_wallet_classes(merchant_id) ON DELETE RESTRICT,
            customer_id uuid NOT NULL,
            object_id varchar(80) NOT NULL UNIQUE
                CONSTRAINT ck_google_object_id CHECK (object_id ~ '^[0-9]+[.]object-[0-9a-f]{32}$'),
            update_tag bigint NOT NULL DEFAULT 1,
            synced_tag bigint,
            has_users boolean,
            issued_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_google_objects_merchant_id UNIQUE (merchant_id, id),
            CONSTRAINT uq_google_objects_customer UNIQUE (merchant_id, customer_id),
            CONSTRAINT fk_google_objects_customer FOREIGN KEY (merchant_id, customer_id)
                REFERENCES customers(merchant_id, id) ON DELETE RESTRICT
        )
    """)
    op.execute("""
        ALTER TABLE wallet_update_jobs ALTER COLUMN pass_id DROP NOT NULL,
            ADD COLUMN google_class_id uuid, ADD COLUMN google_object_id uuid,
            ADD CONSTRAINT ck_wallet_jobs_target CHECK (num_nonnulls(pass_id, google_class_id, google_object_id) = 1)
    """)
    op.execute("DROP INDEX ix_wallet_jobs_due")
    op.execute("""
        CREATE INDEX ix_wallet_jobs_due ON wallet_update_jobs (next_attempt_at, id)
        WHERE status IN ('PENDING', 'PROCESSING') AND pass_id IS NOT NULL
    """)
    op.execute("""
        CREATE INDEX ix_wallet_jobs_due_google ON wallet_update_jobs (next_attempt_at, id)
        WHERE status IN ('PENDING', 'PROCESSING') AND pass_id IS NULL
    """)
    for kind in ("class", "object"):
        target = f"google_{kind}_id"
        op.execute(f"""
            ALTER TABLE wallet_update_jobs ADD CONSTRAINT fk_wallet_jobs_google_{kind}
                FOREIGN KEY (merchant_id, {target}) REFERENCES google_wallet_{kind}{"es" if kind == "class" else "s"}(merchant_id, id)
                ON DELETE RESTRICT
        """)
        op.execute(f"""
            CREATE UNIQUE INDEX uq_wallet_jobs_active_google_{kind} ON wallet_update_jobs ({target})
            WHERE status IN ('PENDING', 'PROCESSING') AND {target} IS NOT NULL
        """)
        op.execute(
            f"CREATE INDEX ix_wallet_jobs_google_{kind} ON wallet_update_jobs ({target}, merchant_id) WHERE {target} IS NOT NULL"
        )
    op.execute("""
        CREATE FUNCTION wallet_queue_google(tenant uuid, customer uuid, class_changed boolean, objects_changed boolean)
        RETURNS void LANGUAGE plpgsql AS $$
        BEGIN
            IF class_changed THEN
                WITH changed AS (
                    UPDATE google_wallet_classes SET update_tag = update_tag + 1, updated_at = clock_timestamp()
                    WHERE merchant_id = tenant RETURNING id
                )
                INSERT INTO wallet_update_jobs (id, merchant_id, google_class_id)
                SELECT gen_random_uuid(), tenant, id FROM changed
                ON CONFLICT (google_class_id) WHERE status IN ('PENDING', 'PROCESSING') AND google_class_id IS NOT NULL
                DO UPDATE SET updated_at = clock_timestamp();
            END IF;
            IF objects_changed THEN
                WITH changed AS (
                    UPDATE google_wallet_objects SET update_tag = update_tag + 1, updated_at = clock_timestamp()
                    WHERE merchant_id = tenant AND (customer IS NULL OR customer_id = customer) RETURNING id
                )
                INSERT INTO wallet_update_jobs (id, merchant_id, google_object_id)
                SELECT gen_random_uuid(), tenant, id FROM changed
                ON CONFLICT (google_object_id) WHERE status IN ('PENDING', 'PROCESSING') AND google_object_id IS NOT NULL
                DO UPDATE SET updated_at = clock_timestamp();
            END IF;
        END;
        $$
    """)
    op.execute("""
        CREATE OR REPLACE FUNCTION wallet_visible_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_TABLE_NAME = 'customers' THEN
                PERFORM wallet_queue_updates(NEW.merchant_id, NEW.id, true);
                PERFORM wallet_queue_google(NEW.merchant_id, NEW.id, false, true);
            ELSIF TG_TABLE_NAME = 'merchants' THEN
                PERFORM wallet_queue_updates(NEW.id, NULL, true);
                PERFORM wallet_queue_google(NEW.id, NULL,
                    ROW(OLD.name, OLD.slug, OLD.logo, OLD.phone, OLD.description)
                        IS DISTINCT FROM ROW(NEW.name, NEW.slug, NEW.logo, NEW.phone, NEW.description),
                    OLD.is_active IS DISTINCT FROM NEW.is_active);
            ELSE
                PERFORM wallet_queue_updates(NEW.merchant_id, NULL, true);
                IF TG_TABLE_NAME <> 'card_designs' THEN
                    PERFORM wallet_queue_google(NEW.merchant_id, NULL, true, false);
                ELSIF ROW(OLD.card_title, OLD.background_color, OLD.strip_image_path)
                        IS DISTINCT FROM ROW(NEW.card_title, NEW.background_color, NEW.strip_image_path) THEN
                    PERFORM wallet_queue_google(NEW.merchant_id, NULL, true, false);
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM google_wallet_classes) OR EXISTS (SELECT 1 FROM google_wallet_objects) THEN
                RAISE EXCEPTION 'Google Wallet downgrade would discard existing provider identities.';
            END IF;
        END $$;
    """)
    op.execute(_APPLE_TRIGGER)
    op.execute("DROP FUNCTION wallet_queue_google(uuid, uuid, boolean, boolean)")
    op.execute("DROP INDEX ix_wallet_jobs_due_google, ix_wallet_jobs_due")
    op.execute("""
        CREATE INDEX ix_wallet_jobs_due ON wallet_update_jobs (next_attempt_at, id)
        WHERE status IN ('PENDING', 'PROCESSING')
    """)
    op.execute("""
        ALTER TABLE wallet_update_jobs DROP CONSTRAINT ck_wallet_jobs_target,
            DROP COLUMN google_class_id, DROP COLUMN google_object_id, ALTER COLUMN pass_id SET NOT NULL
    """)
    op.execute("DROP TABLE google_wallet_objects, google_wallet_classes")

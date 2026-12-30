"""Keep ordered approach points with their branch and refresh affected Wallets."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0026_branch_approaches"
down_revision = "0025_wallet_experience"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("branches", sa.Column("location_label", sa.String(80)))
    op.add_column(
        "branches",
        sa.Column(
            "approach_locations",
            JSONB,
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.create_check_constraint(
        "ck_branch_approach_count",
        "branches",
        "jsonb_typeof(approach_locations) = 'array' AND jsonb_array_length(approach_locations) <= 9",
    )
    # Keep the previous trigger function intact for downgrade. A global ten-branch
    # cutoff no longer works when an individual pass can prioritize its home branch.
    op.execute("DROP TRIGGER wallet_branch_locations ON branches")
    op.execute("""
        CREATE FUNCTION wallet_branch_approaches_changed() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            b branches%ROWTYPE;
            old_apple boolean := false;
            new_apple boolean := false;
            old_google boolean := false;
            new_google boolean := false;
            moved boolean := false;
            copy_changed boolean := false;
            overflow boolean;
        BEGIN
            IF TG_OP <> 'INSERT' THEN
                b := OLD;
                old_apple := OLD.is_active AND OLD.apple_proximity_enabled;
                old_google := OLD.is_active AND OLD.google_proximity_enabled;
            END IF;
            IF TG_OP <> 'DELETE' THEN
                b := NEW;
                new_apple := NEW.is_active AND NEW.apple_proximity_enabled;
                new_google := NEW.is_active AND NEW.google_proximity_enabled;
            END IF;
            IF TG_OP = 'UPDATE' THEN
                moved := ROW(OLD.latitude, OLD.longitude, jsonb_path_query_array(OLD.approach_locations,'$[*].latitude'), jsonb_path_query_array(OLD.approach_locations,'$[*].longitude'))
                    IS DISTINCT FROM ROW(NEW.latitude, NEW.longitude, jsonb_path_query_array(NEW.approach_locations,'$[*].latitude'), jsonb_path_query_array(NEW.approach_locations,'$[*].longitude'));
                copy_changed := ROW(OLD.proximity_radius, OLD.proximity_message, OLD.proximity_message_ar, OLD.proximity_message_en)
                    IS DISTINCT FROM ROW(NEW.proximity_radius, NEW.proximity_message, NEW.proximity_message_ar, NEW.proximity_message_en);
            END IF;
            IF NOT (old_apple OR new_apple OR old_google OR new_google)
                OR NOT EXISTS (SELECT 1 FROM merchants WHERE id=b.merchant_id AND is_active)
                OR NOT EXISTS (SELECT 1 FROM subscriptions s JOIN subscription_branches sb ON sb.subscription_id=s.id
                        WHERE s.merchant_id=b.merchant_id AND sb.branch_id=b.id
                        AND tstzrange(s.starts_at, s.expires_at, '[)') @> statement_timestamp())
            THEN RETURN NULL; END IF;
            IF old_apple <> new_apple OR (new_apple AND (moved OR copy_changed)) THEN
                PERFORM wallet_queue_updates(b.merchant_id,NULL,true);
            END IF;
            IF old_google <> new_google OR (new_google AND moved) THEN
                -- Include the old size on shrink so the final object-only points are removed.
                SELECT coalesce(sum(1+jsonb_array_length(approach_locations)),0) +
                    greatest(CASE WHEN old_google THEN 1+jsonb_array_length(OLD.approach_locations) ELSE 0 END,
                             CASE WHEN new_google THEN 1+jsonb_array_length(NEW.approach_locations) ELSE 0 END) > 10
                    INTO overflow
                FROM branches WHERE merchant_id=b.merchant_id AND id<>b.id AND is_active AND google_proximity_enabled;
                PERFORM wallet_queue_google(b.merchant_id,NULL,true,overflow);
            END IF;
            RETURN NULL;
        END $$;
    """)
    op.execute("""
        CREATE TRIGGER wallet_branch_locations AFTER INSERT OR DELETE OR UPDATE OF
        is_active, proximity_enabled, apple_proximity_enabled, google_proximity_enabled, latitude, longitude,
        approach_locations, proximity_radius, proximity_message, proximity_message_ar, proximity_message_en
        ON branches FOR EACH ROW EXECUTE FUNCTION wallet_branch_approaches_changed()
    """)

    # Existing installations may now include a home branch beyond the old cutoff.
    op.execute("""
        SELECT wallet_queue_updates(merchant_id,NULL,true), wallet_queue_google(merchant_id,NULL,true,true)
        FROM branches WHERE is_active AND proximity_enabled GROUP BY merchant_id HAVING count(*) > 10
    """)


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM branches WHERE approach_locations <> '[]'::jsonb OR location_label IS NOT NULL)"
        )
    ):
        raise RuntimeError(
            "Downgrade would discard configured approach locations or labels."
        )
    op.execute("DROP TRIGGER wallet_branch_locations ON branches")
    op.execute("DROP FUNCTION wallet_branch_approaches_changed()")
    op.execute("""
        CREATE TRIGGER wallet_branch_locations AFTER INSERT OR DELETE OR UPDATE OF
        is_active, proximity_enabled, latitude, longitude, proximity_radius, proximity_message
        ON branches FOR EACH ROW EXECUTE FUNCTION wallet_branch_locations_changed()
    """)
    op.drop_constraint("ck_branch_approach_count", "branches")
    op.drop_column("branches", "approach_locations")
    op.drop_column("branches", "location_label")

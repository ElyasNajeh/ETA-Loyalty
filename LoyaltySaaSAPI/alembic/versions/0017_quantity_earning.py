"""Record staff-entered qualifying purchase quantities in the existing ledger."""

from alembic import op
import sqlalchemy as sa

revision = "0017_quantity_earning"
down_revision = "0016_customer_enrollment"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TYPE loyalty_earning_mode ADD VALUE IF NOT EXISTS 'QUANTITY_BASED'"
    )
    op.add_column("loyalty_transactions", sa.Column("purchase_quantity", sa.Integer()))
    op.create_check_constraint(
        "ck_loyalty_transactions_quantity",
        "loyalty_transactions",
        "purchase_quantity IS NULL OR (purchase_quantity > 0 AND transaction_type = 'EARN' "
        "AND settings_snapshot->>'earning_mode' IS NOT DISTINCT FROM 'QUANTITY_BASED')",
    )


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM loyalty_settings WHERE earning_mode = 'QUANTITY_BASED')
               OR EXISTS (SELECT 1 FROM loyalty_transactions WHERE settings_snapshot->>'earning_mode' = 'QUANTITY_BASED')
            THEN RAISE EXCEPTION 'Quantity earning settings or historical ledger records must be preserved';
            END IF;
        END $$;
    """)
    op.drop_constraint(
        "ck_loyalty_transactions_quantity", "loyalty_transactions", type_="check"
    )
    op.drop_column("loyalty_transactions", "purchase_quantity")
    # PostgreSQL has no DROP VALUE. Keeping the unused label avoids rewriting the settings table.

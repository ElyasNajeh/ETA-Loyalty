"""Persist each customer's separate Wallet proximity preference."""

from alembic import op
import sqlalchemy as sa

revision = "0029_customer_proximity"
down_revision = "0028_reactivation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "customers",
        sa.Column(
            "proximity_notifications_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
    )


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM customers WHERE NOT proximity_notifications_enabled) THEN
                RAISE EXCEPTION 'Customer proximity preferences must be preserved before downgrade.';
            END IF;
        END $$;
    """)
    op.drop_column("customers", "proximity_notifications_enabled")

"""Record customer birth dates and merchant-specific enrollment consent."""

import sqlalchemy as sa

from alembic import op

revision = "0016_customer_enrollment"
down_revision = "0015_subscription_batches"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("customers", sa.Column("date_of_birth", sa.Date()))
    op.create_check_constraint(
        "ck_customers_birth_date",
        "customers",
        "date_of_birth <= (created_at AT TIME ZONE 'Asia/Hebron')::date",
    )
    op.create_table(
        "customer_marketing_consent",
        sa.Column("merchant_id", sa.Uuid(), primary_key=True),
        sa.Column("customer_id", sa.Uuid(), primary_key=True),
        sa.Column("granted", sa.Boolean(), nullable=False),
        sa.Column("language", sa.String(2), nullable=False),
        sa.Column("terms_version", sa.String(32), nullable=False),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["merchant_id", "customer_id"],
            ["customers.merchant_id", "customers.id"],
            name="fk_customer_marketing_consent_scope",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "language IN ('ar', 'en')", name="ck_customer_marketing_consent_language"
        ),
        sa.CheckConstraint(
            "withdrawn_at IS NULL OR (granted AND withdrawn_at >= recorded_at)",
            name="ck_customer_marketing_consent_withdrawal",
        ),
    )


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM customer_marketing_consent)
                OR EXISTS (SELECT 1 FROM customers WHERE date_of_birth IS NOT NULL) THEN
                RAISE EXCEPTION 'Downgrade would discard customer birth dates or consent records.';
            END IF;
        END $$
    """)
    op.drop_table("customer_marketing_consent")
    op.drop_constraint("ck_customers_birth_date", "customers", type_="check")
    op.drop_column("customers", "date_of_birth")

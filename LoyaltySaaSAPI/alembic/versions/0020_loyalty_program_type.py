"""Persist loyalty units without rewriting historical ledger entries."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0020_loyalty_program_type"
down_revision = "0019_marketing_audience"
branch_labels = None
depends_on = None

PROGRAM = postgresql.ENUM("POINTS", "STAMPS", name="loyalty_program_type")


def upgrade() -> None:
    PROGRAM.create(op.get_bind())
    for table in ("loyalty_settings", "loyalty_transactions", "rewards"):
        op.add_column(
            table,
            sa.Column("program_type", PROGRAM, nullable=False, server_default="POINTS"),
        )
    op.add_column(
        "loyalty_settings",
        sa.Column(
            "saved_earning_rules",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "loyalty_transactions", sa.Column("product_snapshot", postgresql.JSONB())
    )
    op.create_table(
        "loyalty_products",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("merchant_id", sa.Uuid(), nullable=False),
        sa.Column("branch_id", sa.Uuid()),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("name_ar", sa.String(120), nullable=False),
        sa.Column("name_en", sa.String(120), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.ForeignKeyConstraint(
            ["merchant_id"],
            ["merchants.id"],
            name="fk_loyalty_products_merchant",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["merchant_id", "branch_id"],
            ["branches.merchant_id", "branches.id"],
            name="fk_loyalty_products_branch",
            ondelete="RESTRICT",
        ),
    )
    op.create_check_constraint(
        "ck_loyalty_products_name_translations",
        "loyalty_products",
        "(name_ar IS NULL AND name_en IS NULL) OR "
        "(name_ar IS NOT NULL AND name_en IS NOT NULL "
        "AND name_ar ~ '[^[:space:]]' AND name_en ~ '[^[:space:]]' "
        "AND char_length(name_ar) <= 120 AND char_length(name_en) <= 120 "
        "AND name IS NOT DISTINCT FROM name_en)",
    )
    op.create_index(
        "ix_loyalty_products_merchant",
        "loyalty_products",
        ["merchant_id", "branch_id", "id"],
    )


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM loyalty_settings WHERE program_type = 'STAMPS' OR saved_earning_rules <> '{}'::jsonb)
                OR EXISTS (SELECT 1 FROM loyalty_transactions WHERE program_type = 'STAMPS' OR product_snapshot IS NOT NULL)
                OR EXISTS (SELECT 1 FROM rewards WHERE program_type = 'STAMPS')
                OR EXISTS (SELECT 1 FROM loyalty_products)
            THEN RAISE EXCEPTION 'Loyalty program history must be preserved';
            END IF;
        END $$;
    """)
    op.drop_table("loyalty_products")
    op.drop_column("loyalty_transactions", "product_snapshot")
    op.drop_column("loyalty_settings", "saved_earning_rules")
    for table in ("loyalty_settings", "loyalty_transactions", "rewards"):
        op.drop_column(table, "program_type")
    PROGRAM.drop(op.get_bind())

"""Add campaign names and persisted audience filters."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0019_marketing_audience"
down_revision = "0018_branch_wallet_designs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("marketing_campaigns", sa.Column("name", sa.String(120)))
    op.add_column(
        "marketing_campaigns", sa.Column("audience_filters", postgresql.JSONB())
    )
    op.create_check_constraint(
        "ck_marketing_audience_object",
        "marketing_campaigns",
        "jsonb_typeof(audience_filters) = 'object'",
    )


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM marketing_campaigns WHERE name IS NOT NULL OR audience_filters IS NOT NULL)
            THEN RAISE EXCEPTION 'Campaign names and audience definitions must be preserved';
            END IF;
        END $$;
    """)
    op.drop_constraint(
        "ck_marketing_audience_object", "marketing_campaigns", type_="check"
    )
    op.drop_column("marketing_campaigns", "audience_filters")
    op.drop_column("marketing_campaigns", "name")

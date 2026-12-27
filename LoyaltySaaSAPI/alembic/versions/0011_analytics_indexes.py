"""Add measured date and employee access paths for the loyalty ledger."""

from alembic import op
from sqlalchemy import text

revision = "0011_analytics_indexes"
down_revision = "0010_subscriptions"
branch_labels = None
depends_on = None

INDEXES = (
    ("ix_loyalty_transactions_reporting_date", ("created_at",)),
    (
        "ix_loyalty_transactions_merchant_actor_date",
        ("merchant_id", "actor_user_id", "created_at"),
    ),
)


def upgrade() -> None:
    context = op.get_context()
    with context.autocommit_block():
        for name, columns in INDEXES:
            if not context.as_sql:
                valid = op.get_bind().scalar(
                    text(
                        "SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass(:index_name)"
                    ),
                    {"index_name": name},
                )
                if valid is False:
                    op.drop_index(name, postgresql_concurrently=True)
            op.create_index(
                name,
                "loyalty_transactions",
                list(columns),
                if_not_exists=True,
                postgresql_concurrently=True,
            )


def downgrade() -> None:
    # Preserve atomic rollback if an older revision refuses the rest of a downgrade.
    for name, _ in reversed(INDEXES):
        op.drop_index(name, if_exists=True)

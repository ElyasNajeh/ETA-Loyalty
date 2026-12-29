"""Support bilingual notification titles on branch wallet designs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0024_wallet_notification_title"
down_revision = "0023_wallet_promotion_channels"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "branch_card_designs", sa.Column("notification_title", JSONB(none_as_null=True))
    )


def downgrade() -> None:
    if (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT EXISTS (SELECT 1 FROM branch_card_designs WHERE notification_title IS NOT NULL)"
            )
        )
        .scalar_one()
    ):
        raise RuntimeError(
            "Downgrade would discard configured Wallet notification titles."
        )
    op.drop_column("branch_card_designs", "notification_title")

"""Keep notification language and recurring birthday titles with the campaign."""

import sqlalchemy as sa
from alembic import op

revision = "0025_wallet_experience"
down_revision = "0024_wallet_notification_title"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "marketing_campaign_recipients",
        sa.Column("notification_language", sa.String(2)),
    )
    op.create_check_constraint(
        "ck_marketing_recipient_language",
        "marketing_campaign_recipients",
        "notification_language IN ('ar', 'en')",
    )
    for suffix in ("ar", "en"):
        op.add_column(
            "marketing_birthday_schedules", sa.Column(f"title_{suffix}", sa.String(80))
        )

    # Refresh existing stamp cards through the existing deduplicated Wallet queues.
    op.execute("""
        SELECT wallet_queue_updates(merchant_id, NULL, true),
               wallet_queue_google(merchant_id, NULL, false, true)
        FROM loyalty_settings WHERE program_type = 'STAMPS'
    """)


def downgrade() -> None:
    if (
        op.get_bind()
        .execute(
            sa.text("""
        SELECT EXISTS (
            SELECT 1 FROM marketing_birthday_schedules
            WHERE title_ar IS NOT NULL OR title_en IS NOT NULL
        ) OR EXISTS (
            SELECT 1 FROM marketing_campaign_recipients WHERE notification_language IS NOT NULL
        )
    """)
        )
        .scalar_one()
    ):
        raise RuntimeError(
            "Downgrade would discard Wallet notification language or campaign titles."
        )
    op.drop_column("marketing_birthday_schedules", "title_en")
    op.drop_column("marketing_birthday_schedules", "title_ar")
    op.drop_constraint(
        "ck_marketing_recipient_language",
        "marketing_campaign_recipients",
        type_="check",
    )
    op.drop_column("marketing_campaign_recipients", "notification_language")

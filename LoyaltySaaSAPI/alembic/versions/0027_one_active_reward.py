"""Enforce one active reward per merchant after checking existing data."""

import sqlalchemy as sa

from alembic import op

revision = "0027_one_active_reward"
down_revision = "0026_branch_approaches"
branch_labels = None
depends_on = None


def upgrade() -> None:
    duplicates = op.get_bind().scalar(
        sa.text(
            "SELECT count(*) FROM (SELECT merchant_id FROM rewards WHERE is_active "
            "GROUP BY merchant_id HAVING count(*) > 1) conflicts"
        )
    )
    if duplicates:
        raise RuntimeError(
            f"{duplicates} merchants have multiple active rewards. "
            "Review the conflicting rewards with their owners before activating this constraint."
        )
    op.create_index(
        "uq_rewards_active_merchant",
        "rewards",
        ["merchant_id"],
        unique=True,
        postgresql_where=sa.text("is_active"),
    )

    op.execute("""
        SELECT wallet_queue_updates(r.merchant_id, NULL, true),
               wallet_queue_google(r.merchant_id, NULL, false, true)
        FROM rewards r JOIN loyalty_settings s ON s.merchant_id = r.merchant_id
        WHERE r.is_active AND r.reward_type = 'VOUCHER'
          AND r.program_type = 'POINTS' AND s.program_type = 'POINTS'
    """)


def downgrade() -> None:
    op.drop_index("uq_rewards_active_merchant", table_name="rewards")

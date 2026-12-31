"""Add disabled-by-default reactivation and durable visit-cycle reservations."""

import sqlalchemy as sa

from alembic import op

revision = "0028_reactivation"
down_revision = "0027_one_active_reward"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "marketing_campaigns",
        sa.Column(
            "reactivation", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
    )
    op.add_column(
        "marketing_campaign_recipients", sa.Column("reactivation_cycle", sa.Uuid())
    )
    op.create_index(
        "uq_marketing_recipient_reactivation",
        "marketing_campaign_recipients",
        ["merchant_id", "customer_id", "reactivation_cycle"],
        unique=True,
        postgresql_where=sa.text("reactivation_cycle IS NOT NULL"),
    )
    op.create_table(
        "marketing_reactivation_schedules",
        sa.Column(
            "merchant_id",
            sa.Uuid(),
            sa.ForeignKey("merchants.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column(
            "owner_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column(
            "inactivity_days",
            sa.Integer(),
            server_default=sa.text("20"),
            nullable=False,
        ),
        sa.Column("local_time", sa.Time(), nullable=False),
        sa.Column("title_ar", sa.String(80)),
        sa.Column("title_en", sa.String(80)),
        sa.Column("message_ar", sa.Text(), nullable=False),
        sa.Column("message_en", sa.Text(), nullable=False),
        sa.Column(
            "delivery_provider", sa.String(6), server_default="GOOGLE", nullable=False
        ),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "inactivity_days BETWEEN 1 AND 366", name="ck_reactivation_inactivity_days"
        ),
        sa.CheckConstraint(
            "delivery_provider IN ('APPLE', 'GOOGLE', 'BOTH')",
            name="ck_marketing_reactivation_provider",
        ),
    )
    op.create_index(
        "ix_reactivation_schedule_due",
        "marketing_reactivation_schedules",
        ["next_run_at", "merchant_id"],
        postgresql_where=sa.text("enabled"),
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM marketing_reactivation_schedules) "
            "OR EXISTS (SELECT 1 FROM marketing_campaigns WHERE reactivation)"
        )
    ):
        raise RuntimeError(
            "Downgrade would discard reactivation configuration or history."
        )
    op.drop_table("marketing_reactivation_schedules")
    op.drop_index(
        "uq_marketing_recipient_reactivation",
        table_name="marketing_campaign_recipients",
    )
    op.drop_column("marketing_campaign_recipients", "reactivation_cycle")
    op.drop_column("marketing_campaigns", "reactivation")

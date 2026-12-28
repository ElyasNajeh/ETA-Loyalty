"""Schedule annual birthday campaigns in the existing Wallet worker."""

import sqlalchemy as sa
from alembic import op

revision = "0021_automatic_birthdays"
down_revision = "0020_loyalty_program_type"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("marketing_campaigns", sa.Column("birthday_occurrence", sa.Date()))
    op.add_column(
        "marketing_campaign_recipients", sa.Column("birthday_occurrence", sa.Date())
    )
    op.create_index(
        "uq_marketing_recipient_birthday",
        "marketing_campaign_recipients",
        ["merchant_id", "customer_id", "birthday_occurrence"],
        unique=True,
        postgresql_where=sa.text("birthday_occurrence IS NOT NULL"),
    )
    op.create_table(
        "marketing_birthday_schedules",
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
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("days_before", sa.Integer(), nullable=False),
        sa.Column("local_time", sa.Time(), nullable=False),
        sa.Column("message_ar", sa.Text(), nullable=False),
        sa.Column("message_en", sa.Text(), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "days_before BETWEEN 0 AND 366", name="ck_birthday_days_before"
        ),
    )
    op.create_index(
        "ix_birthday_schedule_due",
        "marketing_birthday_schedules",
        ["next_run_at", "merchant_id"],
        postgresql_where=sa.text("enabled"),
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM marketing_birthday_schedules) OR "
            "EXISTS (SELECT 1 FROM marketing_campaigns WHERE birthday_occurrence IS NOT NULL)"
        )
    ):
        raise RuntimeError(
            "Downgrading would lose birthday schedules or delivery identity."
        )
    op.drop_table("marketing_birthday_schedules")
    op.drop_index(
        "uq_marketing_recipient_birthday", table_name="marketing_campaign_recipients"
    )
    op.drop_column("marketing_campaign_recipients", "birthday_occurrence")
    op.drop_column("marketing_campaigns", "birthday_occurrence")

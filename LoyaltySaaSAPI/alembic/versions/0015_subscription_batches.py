"""Record atomic groups of independent branch payments."""

from alembic import op
import sqlalchemy as sa

revision = "0015_subscription_batches"
down_revision = "0014_branch_subscriptions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "subscription_payment_batches",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "merchant_id",
            sa.Uuid(),
            sa.ForeignKey("merchants.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "recorded_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("request_fingerprint", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.UniqueConstraint("merchant_id", "id", name="uq_subscription_batches_scope"),
    )
    op.execute("""
        CREATE TRIGGER subscription_batches_history BEFORE UPDATE OR DELETE ON subscription_payment_batches
          FOR EACH ROW EXECUTE FUNCTION subscription_protect_history()
    """)
    op.add_column("subscription_payments", sa.Column("batch_id", sa.Uuid()))
    op.create_foreign_key(
        "fk_subscription_payments_batch",
        "subscription_payments",
        "subscription_payment_batches",
        ["merchant_id", "batch_id"],
        ["merchant_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "ck_subscription_payments_batch_allocation",
        "subscription_payments",
        "batch_id IS NULL OR (branch_id IS NOT NULL AND payment_type <> 'BRANCH_UPGRADE')",
    )
    op.create_index(
        "uq_subscription_payment_batch_branch",
        "subscription_payments",
        ["batch_id", "branch_id"],
        unique=True,
        postgresql_where=sa.text("batch_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM subscription_payment_batches) THEN
                RAISE EXCEPTION 'Downgrade would discard recorded payment grouping.';
            END IF;
        END $$
    """)
    op.drop_index(
        "uq_subscription_payment_batch_branch", table_name="subscription_payments"
    )
    op.drop_constraint(
        "ck_subscription_payments_batch_allocation",
        "subscription_payments",
        type_="check",
    )
    op.drop_constraint(
        "fk_subscription_payments_batch", "subscription_payments", type_="foreignkey"
    )
    op.drop_column("subscription_payments", "batch_id")
    op.drop_table("subscription_payment_batches")

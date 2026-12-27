"""Store session-bound email change verification challenges."""

from alembic import op
import sqlalchemy as sa

revision = "0013_email_change"
down_revision = "0012_bilingual_content"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "email_change_challenges",
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "session_id",
            sa.Uuid(),
            sa.ForeignKey("auth_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("challenge_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("code_hash", sa.String(64), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True)),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
        sa.Column("invalidated_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("attempts BETWEEN 0 AND 5", name="ck_email_change_attempts"),
        sa.CheckConstraint("expires_at > created_at", name="ck_email_change_lifetime"),
    )
    op.create_index(
        "ix_email_change_challenges_session_id",
        "email_change_challenges",
        ["session_id"],
    )
    op.create_index(
        "ix_email_change_challenges_expires_at",
        "email_change_challenges",
        ["expires_at"],
    )


def downgrade() -> None:
    op.drop_table("email_change_challenges")

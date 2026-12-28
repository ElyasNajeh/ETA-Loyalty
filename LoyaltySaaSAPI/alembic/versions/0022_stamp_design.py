"""Store branch stamp artwork preferences without replacing loyalty cards."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0022_stamp_design"
down_revision = "0021_automatic_birthdays"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("branch_card_designs", sa.Column("stamp_style", JSONB()))
    op.add_column("branch_card_designs", sa.Column("stamp_image_path", sa.String(36)))
    op.create_check_constraint(
        "ck_branch_card_stamp_asset",
        "branch_card_designs",
        "stamp_image_path ~ '^[0-9a-f]{32}[.]png$'",
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM branch_card_designs WHERE stamp_style IS NOT NULL OR stamp_image_path IS NOT NULL)"
        )
    ):
        raise RuntimeError("Downgrading would lose stamp card artwork.")
    op.drop_constraint(
        "ck_branch_card_stamp_asset", "branch_card_designs", type_="check"
    )
    op.drop_column("branch_card_designs", "stamp_image_path")
    op.drop_column("branch_card_designs", "stamp_style")

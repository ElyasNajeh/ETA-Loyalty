"""Persist independent branch designs and preserve existing Google class assignment."""

from alembic import op

revision = "0018_branch_wallet_designs"
down_revision = "0017_quantity_earning"
branch_labels = None
depends_on = None


def upgrade() -> None:
    statements = """
        CREATE TABLE branch_card_designs (
            branch_id uuid PRIMARY KEY, merchant_id uuid NOT NULL,
            card_title varchar(80) NOT NULL, card_title_ar varchar(80), card_title_en varchar(80),
            background_color varchar(7) NOT NULL, foreground_color varchar(7) NOT NULL, label_color varchar(7) NOT NULL,
            logo_path varchar(36), strip_image_path varchar(36), updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_branch_card_design_branch FOREIGN KEY (merchant_id, branch_id)
                REFERENCES branches(merchant_id, id) ON DELETE RESTRICT,
            CONSTRAINT ck_branch_card_design_title CHECK (card_title ~ '[^[:space:]]'),
            CONSTRAINT ck_branch_card_designs_card_title_translations CHECK (
                (card_title_ar IS NULL AND card_title_en IS NULL) OR
                (card_title_ar IS NOT NULL AND card_title_en IS NOT NULL
                 AND card_title_ar ~ '[^[:space:]]' AND card_title_en ~ '[^[:space:]]'
                 AND char_length(card_title_ar) <= 80 AND char_length(card_title_en) <= 80
                 AND card_title IS NOT DISTINCT FROM card_title_en)),
            CONSTRAINT ck_branch_card_design_colors CHECK (
                background_color ~ '^#[0-9A-Fa-f]{6}$' AND foreground_color ~ '^#[0-9A-Fa-f]{6}$'
                AND label_color ~ '^#[0-9A-Fa-f]{6}$'),
            CONSTRAINT ck_branch_card_design_assets CHECK (
                logo_path ~ '^[0-9a-f]{32}[.]png$' AND strip_image_path ~ '^[0-9a-f]{32}[.]png$')
        );
        CREATE INDEX ix_branch_card_design_merchant ON branch_card_designs(merchant_id, branch_id);
        ALTER TABLE google_wallet_objects ADD COLUMN class_ref uuid;
        UPDATE google_wallet_objects AS object SET class_ref = class.id
          FROM google_wallet_classes AS class WHERE object.merchant_id = class.merchant_id;
        ALTER TABLE google_wallet_objects ALTER COLUMN class_ref SET NOT NULL,
            DROP CONSTRAINT google_wallet_objects_merchant_id_fkey,
            ADD CONSTRAINT fk_google_objects_class FOREIGN KEY (merchant_id, class_ref)
                REFERENCES google_wallet_classes(merchant_id, id) ON DELETE RESTRICT;
        ALTER TABLE google_wallet_classes DROP CONSTRAINT google_wallet_classes_merchant_id_key,
            ADD COLUMN branch_id uuid,
            ADD CONSTRAINT fk_google_classes_branch FOREIGN KEY (merchant_id, branch_id)
                REFERENCES branches(merchant_id, id) ON DELETE RESTRICT,
            ADD CONSTRAINT uq_google_classes_scope UNIQUE NULLS NOT DISTINCT (merchant_id, branch_id);
    """
    for statement in statements.strip().split(";"):
        if statement.strip():
            op.execute(statement)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM branch_card_designs)
               OR EXISTS (SELECT 1 FROM google_wallet_classes WHERE branch_id IS NOT NULL)
            THEN RAISE EXCEPTION 'Branch branding and existing Google class assignments must be preserved';
            END IF;
        END $$;
    """)
    statements = """
        ALTER TABLE google_wallet_classes ADD CONSTRAINT google_wallet_classes_merchant_id_key UNIQUE (merchant_id),
            DROP CONSTRAINT uq_google_classes_scope, DROP COLUMN branch_id;
        ALTER TABLE google_wallet_objects DROP COLUMN class_ref,
            ADD CONSTRAINT google_wallet_objects_merchant_id_fkey FOREIGN KEY (merchant_id)
                REFERENCES google_wallet_classes(merchant_id) ON DELETE RESTRICT;
        DROP TABLE branch_card_designs;
    """
    for statement in statements.strip().split(";"):
        if statement.strip():
            op.execute(statement)

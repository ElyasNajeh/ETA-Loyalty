"""Store Arabic and English business content alongside existing text."""

import sqlalchemy as sa
from alembic import op

revision = "0012_bilingual_content"
down_revision = "0011_analytics_indexes"
branch_labels = None
depends_on = None

# Each entry contains the field name, maximum length, and whether it uses TEXT.
FIELDS = {
    "merchants": (
        ("name", 200, False),
        ("business_type", 120, False),
        ("description", 4000, True),
    ),
    "branches": (
        ("name", 200, False),
        ("address", 2000, True),
        ("proximity_message", 1000, True),
    ),
    "rewards": (("name", 200, False), ("description", 4000, True)),
    "card_designs": (("card_title", 80, False),),
    "marketing_campaigns": (("title", 80, False), ("message", 500, True)),
}


def _distinct(columns: tuple[str, ...]) -> str:
    old = ", ".join(f"OLD.{column}" for column in columns)
    new = ", ".join(f"NEW.{column}" for column in columns)
    return f"ROW({old}) IS DISTINCT FROM ROW({new})"


def _wallet_triggers(*, bilingual: bool) -> None:
    merchant = ("name", "slug", "logo", "phone", "description")
    design = ("card_title", "background_color", "strip_image_path")
    if bilingual:
        merchant += ("name_ar", "name_en", "description_ar", "description_en")
        design += ("card_title_ar", "card_title_en")
    op.execute(f"""
        CREATE OR REPLACE FUNCTION wallet_visible_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_TABLE_NAME = 'customers' THEN
                PERFORM wallet_queue_updates(NEW.merchant_id, NEW.id, true);
                PERFORM wallet_queue_google(NEW.merchant_id, NEW.id, false, true);
            ELSIF TG_TABLE_NAME = 'merchants' THEN
                PERFORM wallet_queue_updates(NEW.id, NULL, true);
                PERFORM wallet_queue_google(NEW.id, NULL, {_distinct(merchant)},
                    OLD.is_active IS DISTINCT FROM NEW.is_active);
            ELSE
                PERFORM wallet_queue_updates(NEW.merchant_id, NULL, true);
                IF TG_TABLE_NAME <> 'card_designs' THEN
                    PERFORM wallet_queue_google(NEW.merchant_id, NULL, true, false);
                ELSIF {_distinct(design)} THEN
                    PERFORM wallet_queue_google(NEW.merchant_id, NULL, true, false);
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    merchant += ("is_active",)
    design += ("foreground_color", "label_color")
    op.execute("DROP TRIGGER wallet_merchant_change ON merchants")
    op.execute(f"""
        CREATE TRIGGER wallet_merchant_change AFTER UPDATE OF {", ".join(merchant)} ON merchants
        FOR EACH ROW WHEN ({_distinct(merchant)}) EXECUTE FUNCTION wallet_visible_change()
    """)
    op.execute("DROP TRIGGER wallet_design_change ON card_designs")
    op.execute(f"""
        CREATE TRIGGER wallet_design_change AFTER UPDATE ON card_designs
        FOR EACH ROW WHEN ({_distinct(design)}) EXECUTE FUNCTION wallet_visible_change()
    """)
    title = "left(wallet_default_title(NEW.name), 80)"
    columns = "merchant_id, card_title"
    values = f"NEW.id, {title}"
    if bilingual:
        columns += ", card_title_ar, card_title_en"
        values += f""", CASE WHEN NEW.name_ar IS NOT NULL THEN
            left('بطاقة ولاء ' || btrim(regexp_replace(NEW.name_ar, '[[:space:][:cntrl:]]+', ' ', 'g')), 80)
            END, CASE WHEN NEW.name_en IS NOT NULL THEN {title} END"""
    op.execute(f"""
        CREATE OR REPLACE FUNCTION wallet_initialize_design() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO card_designs ({columns}) VALUES ({values});
            RETURN NEW;
        END;
        $$
    """)


def upgrade() -> None:
    for table, fields in FIELDS.items():
        for field, limit, use_text in fields:
            ar, en = f"{field}_ar", f"{field}_en"
            for column in (ar, en):
                op.add_column(
                    table,
                    sa.Column(column, sa.Text() if use_text else sa.String(limit)),
                )
            op.create_check_constraint(
                f"ck_{table}_{field}_translations",
                table,
                f"({ar} IS NULL AND {en} IS NULL) OR "
                f"({ar} IS NOT NULL AND {en} IS NOT NULL "
                f"AND {ar} ~ '[^[:space:]]' AND {en} ~ '[^[:space:]]' "
                f"AND char_length({ar}) <= {limit} AND char_length({en}) <= {limit} "
                f"AND {field} IS NOT DISTINCT FROM {en})",
            )
    _wallet_triggers(bilingual=True)
    op.execute("""
        CREATE FUNCTION marketing_keep_translations() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'A sending marketing campaign cannot be edited' USING ERRCODE = '23514';
        END;
        $$
    """)
    columns = ("title_ar", "title_en", "message_ar", "message_en")
    op.execute(f"""
        CREATE TRIGGER marketing_translation_history BEFORE UPDATE ON marketing_campaigns
        FOR EACH ROW WHEN (OLD.status = 'SENDING' AND {_distinct(columns)})
        EXECUTE FUNCTION marketing_keep_translations()
    """)


def downgrade() -> None:
    op.execute(f"LOCK TABLE {', '.join(FIELDS)} IN ACCESS EXCLUSIVE MODE")
    existing = " OR ".join(
        f"EXISTS (SELECT 1 FROM {table} WHERE {field}_ar IS NOT NULL OR {field}_en IS NOT NULL)"
        for table, fields in FIELDS.items()
        for field, _, _ in fields
    )
    op.execute(f"""
        DO $$ BEGIN
            IF {existing} THEN
                RAISE EXCEPTION 'Bilingual downgrade would discard persisted translations.';
            END IF;
        END $$
    """)
    op.execute("DROP TRIGGER marketing_translation_history ON marketing_campaigns")
    op.execute("DROP FUNCTION marketing_keep_translations()")
    _wallet_triggers(bilingual=False)
    for table, fields in FIELDS.items():
        for field, _, _ in fields:
            op.drop_constraint(f"ck_{table}_{field}_translations", table, type_="check")
            op.drop_column(table, f"{field}_en")
            op.drop_column(table, f"{field}_ar")

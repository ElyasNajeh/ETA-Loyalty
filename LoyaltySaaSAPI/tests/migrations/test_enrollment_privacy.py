from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_birth_date_and_consent_migration_preserves_legacy_rows_and_guards_downgrade(
    database, run_migration
):
    name, engine = database
    previous = "0015_subscription_batches"
    await run_migration(name, "upgrade", previous)
    ids = {key: uuid4() for key in ("merchant", "branch", "customer", "foreign")}
    async with engine.begin() as db:
        await db.execute(
            text("""INSERT INTO merchants (id, name, slug, business_type) VALUES
                              (:merchant, 'Fixture', 'fixture', 'Retail'), (:foreign, 'Other', 'other', 'Retail')"""),
            ids,
        )
        await db.execute(
            text(
                "INSERT INTO branches (id, merchant_id, name, address) VALUES (:branch, :merchant, 'Shop', 'Street')"
            ),
            ids,
        )
        await db.execute(
            text("""INSERT INTO customers (id, merchant_id, registration_branch_id, full_name, phone)
                              VALUES (:customer, :merchant, :branch, 'Legacy member', '+12025550144')"""),
            ids,
        )
    await run_migration(name, "upgrade", "head")
    await engine.dispose()
    async with engine.connect() as db:
        assert (
            await db.execute(text("SELECT phone, date_of_birth FROM customers"))
        ).one() == ("+12025550144", None)
        assert (
            await db.scalar(text("SELECT count(*) FROM customer_marketing_consent"))
            == 0
        )
    await run_migration(name, "downgrade", previous)
    await run_migration(name, "upgrade", "head")
    await engine.dispose()
    assert "No new upgrade operations" in await run_migration(name, "check")
    with pytest.raises(IntegrityError, match="ck_customers_birth_date"):
        async with engine.begin() as db:
            await db.execute(text("UPDATE customers SET date_of_birth = '9999-12-31'"))
    with pytest.raises(IntegrityError, match="fk_customer_marketing_consent_scope"):
        async with engine.begin() as db:
            await db.execute(
                text("""INSERT INTO customer_marketing_consent (merchant_id, customer_id, granted, language, terms_version)
                                  VALUES (:foreign, :customer, true, 'ar', 'promotional-v1')"""),
                ids,
            )
    async with engine.begin() as db:
        await db.execute(text("UPDATE customers SET date_of_birth = '2000-02-29'"))
    result = await run_migration(name, "downgrade", previous, succeeds=False)
    assert "Downgrade would discard customer birth dates or consent records" in result

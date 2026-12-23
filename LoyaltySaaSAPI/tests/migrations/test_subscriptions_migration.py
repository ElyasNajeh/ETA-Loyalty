from uuid import uuid4

import pytest
from sqlalchemy import text

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
PREVIOUS = "0009_wallet_marketing"
HEAD = "0013_email_change"


async def test_populated_upgrade_and_disposable_round_trip(database, run_migration):
    name, engine = database
    await run_migration(name, "upgrade", PREVIOUS)
    ids = {key: uuid4() for key in ("merchant", "branch", "customer", "apple", "class", "google")}
    async with engine.begin() as db:
        for sql in (
            "INSERT INTO merchants (id, name, slug, business_type) VALUES (:merchant, 'Fixture', 'fixture', 'Retail')",
            """INSERT INTO branches (id, merchant_id, name, address, latitude, longitude, proximity_enabled)
               VALUES (:branch, :merchant, 'Shop', 'Address', 31.5, 35.1, true)""",
            """INSERT INTO customers (id, merchant_id, registration_branch_id, full_name, phone)
               VALUES (:customer, :merchant, :branch, 'Member', '+12025550140')""",
            """INSERT INTO apple_wallet_passes (id, merchant_id, customer_id, serial_number, authentication_token)
               VALUES (:apple, :merchant, :customer, repeat('a',32), 'synthetic-token')""",
            """INSERT INTO google_wallet_classes (id, merchant_id, class_id)
               VALUES (:class, :merchant, '12.class-' || repeat('b',32))""",
            """INSERT INTO google_wallet_objects (id, merchant_id, customer_id, object_id)
               VALUES (:google, :merchant, :customer, '12.object-' || repeat('c',32))""",
        ):
            await db.execute(text(sql), ids)
    for _ in range(2):
        assert HEAD in await run_migration(name, "upgrade", HEAD)
        await engine.dispose()
        assert "No new upgrade operations" in await run_migration(name, "check")
        async with engine.connect() as db:
            assert await db.scalar(text("SELECT count(*) FROM subscriptions")) == 0
            assert await db.scalar(text("SELECT count(*) FROM subscription_payments")) == 0
            defaults = (await db.execute(text("""
                SELECT annual_base_price, semiannual_base_price, annual_extra_branch_price, semiannual_extra_branch_price,
                       auto_pricing_max_branches, default_trial_days FROM subscription_settings
            """))).one()
            assert defaults == (400, 250, 200, 150, 5, 14)
            assert await db.scalar(text("SELECT registration_branch_id FROM customers")) == ids["branch"]
            assert await db.scalar(text("SELECT serial_number FROM apple_wallet_passes")) == "a" * 32
            assert await db.scalar(text("SELECT object_id FROM google_wallet_objects")) == "12.object-" + "c" * 32
            assert await db.scalar(text("SELECT count(*) FROM wallet_update_jobs WHERE status = 'PENDING'")) == 2
        await run_migration(name, "downgrade", PREVIOUS)
    await run_migration(name, "upgrade", HEAD)
    async with engine.begin() as db:
        await db.execute(text("UPDATE subscription_settings SET default_trial_days = 21"))
    rejected = await run_migration(name, "downgrade", PREVIOUS, succeeds=False)
    assert "discard history or changed settings" in rejected

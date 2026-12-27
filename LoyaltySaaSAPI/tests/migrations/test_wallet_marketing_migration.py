from uuid import uuid4

import pytest
from sqlalchemy import text

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
PREVIOUS = "0008_google_wallet"
HEAD = "head"


async def test_populated_migration_preserves_wallet_and_branch_data(
    database, run_migration
):
    name, engine = database
    await run_migration(name, "upgrade", PREVIOUS)
    ids = {key: uuid4() for key in ("merchant", "branch", "customer", "pass", "class")}
    async with engine.begin() as db:
        await db.execute(
            text("""
            INSERT INTO merchants (id, name, slug, business_type) VALUES (:merchant, 'Fixture', 'fixture', 'Retail')
        """),
            ids,
        )
        await db.execute(
            text("""
            INSERT INTO branches (id, merchant_id, name, address, latitude, longitude, proximity_enabled,
                                  proximity_radius, proximity_message, working_hours)
            VALUES (:branch, :merchant, 'Shop', 'Address', 31, 35, true, 150, 'Nearby', '{"mon":[]}'::jsonb)
        """),
            ids,
        )
        await db.execute(
            text("""
            INSERT INTO customers (id, merchant_id, registration_branch_id, full_name, phone)
            VALUES (:customer, :merchant, :branch, 'Customer', '+12025550144')
        """),
            ids,
        )
        await db.execute(
            text("""
            INSERT INTO apple_wallet_passes (id, merchant_id, customer_id, serial_number, authentication_token)
            VALUES (:pass, :merchant, :customer, repeat('a',32), 'synthetic')
        """),
            ids,
        )
        await db.execute(
            text("""
            INSERT INTO google_wallet_classes (id, merchant_id, class_id)
            VALUES (:class, :merchant, '12.class-' || repeat('b',32))
        """),
            ids,
        )
    for _ in range(2):
        await run_migration(name, "upgrade", HEAD)
        await engine.dispose()
        assert "No new upgrade operations" in await run_migration(name, "check")
        async with engine.connect() as db:
            assert (
                await db.execute(
                    text(
                        "SELECT marketing_enabled, marketing_daily_limit FROM merchants"
                    )
                )
            ).one() == (True, 3)
            assert (
                await db.execute(
                    text(
                        "SELECT proximity_radius, proximity_message, working_hours FROM branches"
                    )
                )
            ).one() == (150, "Nearby", {"mon": []})
            assert (
                await db.scalar(text("SELECT serial_number FROM apple_wallet_passes"))
                == "a" * 32
            )
            assert (
                await db.scalar(text("SELECT class_id FROM google_wallet_classes"))
                == "12.class-" + "b" * 32
            )
            assert await db.scalar(text("SELECT count(*) FROM wallet_update_jobs")) == 2
        await run_migration(name, "downgrade", PREVIOUS)
    await run_migration(name, "upgrade", HEAD)
    async with engine.begin() as db:
        await db.execute(text("UPDATE merchants SET marketing_daily_limit=5"))
    result = await run_migration(name, "downgrade", PREVIOUS, succeeds=False)
    assert "discard campaign history or policies" in result

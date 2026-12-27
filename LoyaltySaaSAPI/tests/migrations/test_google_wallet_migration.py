from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
PREVIOUS = "0007_apple_wallet"
HEAD = "head"


async def test_existing_apple_jobs_survive_google_migration_and_downgrade(
    database, run_migration
):
    name, engine = database
    await run_migration(name, "upgrade", PREVIOUS)
    ids = {
        key: uuid4()
        for key in ("merchant", "other", "branch", "customer", "pass", "job")
    }
    async with engine.begin() as db:
        await db.execute(
            text("""
            INSERT INTO merchants (id, name, slug, business_type)
            VALUES (:merchant, 'Existing Merchant', 'existing', 'Retail'), (:other, 'Another', 'another', 'Retail')
        """),
            ids,
        )
        await db.execute(
            text("""
            INSERT INTO branches (id, merchant_id, name, address) VALUES (:branch, :merchant, 'Store', 'Address')
        """),
            ids,
        )
        await db.execute(
            text("""
            INSERT INTO customers (id, merchant_id, registration_branch_id, full_name, phone)
            VALUES (:customer, :merchant, :branch, 'Customer', '+12025550143')
        """),
            ids,
        )
        await db.execute(
            text("""
            INSERT INTO apple_wallet_passes (id, merchant_id, customer_id, serial_number, authentication_token)
            VALUES (:pass, :merchant, :customer, repeat('a', 32), 'synthetic')
        """),
            ids,
        )
        await db.execute(
            text(
                "INSERT INTO wallet_update_jobs (id, merchant_id, pass_id) VALUES (:job, :merchant, :pass)"
            ),
            ids,
        )
    for _ in range(2):
        await run_migration(name, "upgrade", HEAD)
        await engine.dispose()
        async with engine.connect() as db:
            assert (
                await db.scalar(text("SELECT pass_id FROM wallet_update_jobs"))
                == ids["pass"]
            )
            assert (
                await db.scalar(text("SELECT count(*) FROM google_wallet_classes")) == 0
            )
        assert "No new upgrade operations" in await run_migration(name, "check")
        await run_migration(name, "downgrade", PREVIOUS)
    await run_migration(name, "upgrade", HEAD)
    await engine.dispose()
    ids["class"] = uuid4()
    async with engine.begin() as db:
        await db.execute(
            text("""
            INSERT INTO google_wallet_classes (id, merchant_id, class_id)
            VALUES (:class, :merchant, '12.class-' || repeat('a', 32))
        """),
            ids,
        )
    for sql in (
        "INSERT INTO wallet_update_jobs (id, merchant_id) VALUES (gen_random_uuid(), :merchant)",
        "INSERT INTO wallet_update_jobs (id, merchant_id, google_class_id) VALUES (gen_random_uuid(), :other, :class)",
        "INSERT INTO wallet_update_jobs (id, merchant_id, pass_id, google_class_id) VALUES (gen_random_uuid(), :merchant, :pass, :class)",
        "INSERT INTO google_wallet_classes (id, merchant_id, class_id) VALUES (gen_random_uuid(), :other, '12.class-' || repeat('a', 32))",
        """INSERT INTO google_wallet_objects (id, merchant_id, customer_id, object_id, class_ref)
           VALUES (gen_random_uuid(), :other, :customer, '12.object-' || repeat('a', 32), :class)""",
    ):
        with pytest.raises(IntegrityError):
            async with engine.begin() as db:
                await db.execute(text(sql), ids)
    result = await run_migration(name, "downgrade", PREVIOUS, succeeds=False)
    assert "discard existing provider identities" in result
    assert HEAD in await run_migration(name, "current")

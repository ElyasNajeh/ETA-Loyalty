from uuid import uuid4

import pytest
from sqlalchemy import text

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
OLD = "0006_rewards_redemption"
HEAD = "0023_wallet_promotion_channels"


async def test_wallet_migration_backfill_upgrade_and_safe_downgrade(
    database, run_migration
):
    name, engine = database
    await run_migration(name, "upgrade", OLD)
    old_merchant, new_merchant, branch, customer = (uuid4() for _ in range(4))
    async with engine.begin() as db:
        await db.execute(
            text("""
            INSERT INTO merchants (id, name, slug, business_type) VALUES (:id, 'Old Merchant', 'old', 'Retail')
        """),
            {"id": old_merchant},
        )
        await db.execute(
            text("""
            INSERT INTO branches (id, merchant_id, name, address) VALUES (:branch, :merchant, 'Store', 'Address')
        """),
            {"branch": branch, "merchant": old_merchant},
        )
        await db.execute(
            text("""
            INSERT INTO customers (id, merchant_id, registration_branch_id, full_name, phone)
            VALUES (:customer, :merchant, :branch, 'Existing Customer', '+12025550143')
        """),
            {"customer": customer, "merchant": old_merchant, "branch": branch},
        )
        original = (
            await db.execute(
                text(
                    "SELECT loyalty_code, points_balance, registration_branch_id FROM customers"
                )
            )
        ).one()
    await run_migration(name, "upgrade", "head")
    async with engine.begin() as db:
        assert (
            await db.scalar(
                text("SELECT card_title FROM card_designs WHERE merchant_id = :id"),
                {"id": old_merchant},
            )
            == "Old Merchant Card"
        )
        assert await db.scalar(text("SELECT count(*) FROM apple_wallet_passes")) == 0
        await db.execute(
            text("""
            INSERT INTO merchants (id, name, slug, business_type) VALUES (:id, repeat('A', 150), 'new', 'Retail')
        """),
            {"id": new_merchant},
        )
        assert (
            await db.scalar(
                text("SELECT card_title FROM card_designs WHERE merchant_id = :id"),
                {"id": new_merchant},
            )
            == "A" * 75 + " Card"
        )
    assert "No new upgrade operations" in await run_migration(name, "check")
    await run_migration(name, "downgrade", OLD)
    async with engine.connect() as db:
        assert (
            await db.scalar(text("SELECT to_regclass('public.card_designs')")) is None
        )
        assert (
            await db.execute(
                text(
                    "SELECT loyalty_code, points_balance, registration_branch_id FROM customers"
                )
            )
        ).one() == original
    await run_migration(name, "upgrade", "head")
    async with engine.begin() as db:
        assert await db.scalar(text("SELECT count(*) FROM card_designs")) == 2
        await db.execute(
            text("""
            INSERT INTO apple_wallet_passes (id, merchant_id, customer_id, serial_number, authentication_token)
            VALUES (gen_random_uuid(), :merchant, :customer, repeat('a', 32), 'synthetic-credential')
        """),
            {"merchant": old_merchant, "customer": customer},
        )
    result = await run_migration(name, "downgrade", OLD, succeeds=False)
    assert "discard pass, branding, or revocation data" in result
    assert HEAD in await run_migration(name, "current")

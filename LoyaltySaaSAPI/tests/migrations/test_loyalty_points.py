import re
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
PREVIOUS = "0004_customer_enrollment"
HEAD = "0023_wallet_promotion_channels"


async def test_existing_customers_and_merchants_get_defaults_without_profile_changes(
    database, run_migration
):
    name, engine = database
    await run_migration(name, "upgrade", PREVIOUS)
    merchant, inactive_merchant, branch, customer, second, future = (
        uuid4() for _ in range(6)
    )
    async with engine.begin() as db:
        await db.execute(
            text("""
            INSERT INTO merchants (id, name, business_type, slug, is_active)
            VALUES (:merchant, 'Old Shop', 'Retail', 'old-shop', true),
                   (:inactive, 'Inactive Shop', 'Retail', 'inactive-shop', false)
        """),
            {"merchant": merchant, "inactive": inactive_merchant},
        )
        await db.execute(
            text("""
            INSERT INTO branches (id, merchant_id, name, address) VALUES (:branch, :merchant, 'Main', 'Test Street')
        """),
            {"branch": branch, "merchant": merchant},
        )
        existing = await db.execute(
            text("""
            INSERT INTO customers (id, merchant_id, registration_branch_id, full_name, phone, is_active)
            VALUES (:id, :merchant, :branch, 'Existing customer', '+972501234567', false),
                   (:second, :merchant, :branch, 'Another customer', '+972501234568', true)
            RETURNING *
        """),
            {"id": customer, "second": second, "merchant": merchant, "branch": branch},
        )
        original = {row["id"]: dict(row) for row in existing.mappings()}

    await run_migration(name, "upgrade", "head")
    await run_migration(name, "upgrade", "head")
    assert HEAD in await run_migration(name, "current")
    assert "No new upgrade operations" in await run_migration(name, "check")
    async with engine.begin() as db:
        await db.execute(
            text(
                "INSERT INTO merchants (id, name, business_type, slug) VALUES (:id, 'New', 'Retail', 'new')"
            ),
            {"id": future},
        )
        settings = (
            (await db.execute(text("SELECT * FROM loyalty_settings"))).mappings().all()
        )
        assert {row["merchant_id"] for row in settings} == {
            merchant,
            inactive_merchant,
            future,
        }
        for row in settings:
            assert (
                row["earning_mode"] == "PURCHASE_BASED"
                and row["rounding_mode"] == "FLOOR"
            )
            assert (
                row["purchase_amount_per_rule"] == Decimal(10)
                and row["points_per_rule"] == 1
            )
            assert (
                row["minimum_purchase_amount"] == 0
                and row["maximum_points_per_transaction"] is None
            )
            assert (row["currency"], row["version"]) == ("ILS", 1)
        all_customers = (
            (await db.execute(text("SELECT * FROM customers"))).mappings().all()
        )
        codes = set()
        for row in all_customers:
            fields = original[row["id"]]
            assert {field: row[field] for field in fields} == fields
            assert row["points_balance"] == 0
            assert re.fullmatch(r"[0-9a-f]{32}", row["loyalty_code"])
            codes.add(row["loyalty_code"])
        assert len(codes) == 2
        new_code = await db.scalar(
            text("""
            INSERT INTO customers (id, merchant_id, registration_branch_id, full_name, phone)
            VALUES (:id, :merchant, :branch, 'New customer', '+972501234569') RETURNING loyalty_code
        """),
            {"id": uuid4(), "merchant": merchant, "branch": branch},
        )
        assert len(new_code) == 32 and new_code not in codes
    with pytest.raises(IntegrityError, match="uq_customers_loyalty_code"):
        async with engine.begin() as db:
            await db.execute(
                text("""
                INSERT INTO customers (id, merchant_id, registration_branch_id, full_name, phone, loyalty_code)
                VALUES (:id, :merchant, :branch, 'Duplicate code', '+972501234570', :code)
            """),
                {
                    "id": uuid4(),
                    "merchant": merchant,
                    "branch": branch,
                    "code": new_code,
                },
            )
    blocked = await run_migration(name, "downgrade", PREVIOUS, succeeds=False)
    assert "would discard customer codes" in blocked
    async with engine.connect() as db:
        assert await db.scalar(text("SELECT count(*) FROM customers")) == 3
        assert await db.scalar(text("SELECT count(*) FROM loyalty_settings")) == 3

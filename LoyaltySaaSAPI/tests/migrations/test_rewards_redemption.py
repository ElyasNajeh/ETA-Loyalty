from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.features.authorization.registry import ROLE_IDS, RoleName

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
PREVIOUS = "0005_loyalty_points"
REVISION = "0006_rewards_redemption"


async def legacy_ledger(engine, sample_hash, *, incompatible=None):
    ids = {
        key: uuid4()
        for key in (
            "merchant",
            "a",
            "b",
            "owner",
            "customer",
            "first",
            "second",
            "reversal",
            "zero",
        )
    }
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    async with engine.begin() as db:
        await db.execute(
            text("""
            INSERT INTO merchants (id, name, business_type, slug) VALUES (:merchant, 'Legacy', 'Retail', 'legacy-reward')
        """),
            ids,
        )
        await db.execute(
            text("""
            INSERT INTO branches (id, merchant_id, name, address, is_active)
            VALUES (:a, :merchant, 'Original', 'Address', false), (:b, :merchant, 'Operation', 'Address', true)
        """),
            ids,
        )
        await db.execute(
            text("""
            INSERT INTO users (id, merchant_id, role_id, username, full_name, email, password_hash)
            VALUES (:owner, :merchant, :role, 'legacy-owner', 'Legacy Owner', 'legacy@example.test', :password)
        """),
            {**ids, "role": ROLE_IDS[RoleName.MERCHANT_OWNER], "password": sample_hash},
        )
        await db.execute(
            text("""
            INSERT INTO customers (id, merchant_id, registration_branch_id, full_name, phone, points_balance)
            VALUES (:customer, :merchant, :a, 'Legacy customer', '+12025550143', :total)
        """),
            {**ids, "total": 6 if incompatible == "total" else 5},
        )
        await db.execute(
            text("""
            INSERT INTO loyalty_transactions (
                id, merchant_id, branch_id, customer_id, actor_user_id, transaction_type, purchase_amount,
                currency, points_delta, balance_before, balance_after, settings_snapshot, reversed_transaction_id,
                reversal_reason, idempotency_key, request_hash, created_at
            ) VALUES
                (:first, :merchant, :a, :customer, :owner, 'EARN', 100, 'ILS', 10, 0, 10, '{}', NULL,
                 NULL, gen_random_uuid(), repeat('a', 64), :first_at),
                (:second, :merchant, :b, :customer, :owner, 'EARN', 50, 'ILS', 5, 10, 15, '{}', NULL,
                 NULL, gen_random_uuid(), repeat('b', 64), :second_at),
                (:zero, :merchant, :a, :customer, :owner, 'EARN', 1, 'ILS', 0, 15, 15, '{}', NULL,
                 NULL, gen_random_uuid(), repeat('c', 64), :zero_at)
        """),
            {
                **ids,
                "first_at": now,
                "second_at": now + timedelta(seconds=1),
                "zero_at": now + timedelta(seconds=2),
            },
        )
        await db.execute(
            text("""
            INSERT INTO loyalty_transactions (
                id, merchant_id, branch_id, customer_id, actor_user_id, transaction_type, purchase_amount,
                currency, points_delta, balance_before, balance_after, settings_snapshot, reversed_transaction_id,
                reversal_reason, idempotency_key, request_hash, created_at
            ) VALUES (:reversal, :merchant, :b, :customer, :owner, 'REVERSAL', 100, 'ILS', -10, 15, 5, '{}',
                      :first, 'Corrected purchase at another branch', gen_random_uuid(), repeat('d', 64), :created)
        """),
            {
                **ids,
                "created": now
                + timedelta(seconds=-1 if incompatible == "branch" else 3),
            },
        )
    return ids


async def test_backfill_original_source_and_preserve_populated_ledger(
    database, run_migration, sample_hash
):
    name, engine = database
    await run_migration(name, "upgrade", PREVIOUS)
    ids = await legacy_ledger(engine, sample_hash)
    async with engine.connect() as db:
        original = (
            (await db.execute(text("SELECT * FROM loyalty_transactions ORDER BY id")))
            .mappings()
            .all()
        )
    for _ in range(2):
        await run_migration(name, "upgrade", "head")
        # The production API starts after Alembic. Discard the test pool's pre-migration prepared statements too.
        await engine.dispose()
        assert "No new upgrade operations" in await run_migration(name, "check")
        async with engine.connect() as db:
            allocations = (
                (
                    await db.execute(
                        text("""
                SELECT transaction_id, branch_id, points_delta FROM loyalty_transaction_allocations
            """)
                    )
                )
                .tuples()
                .all()
            )
            assert set(allocations) == {
                (ids["first"], ids["a"], 10),
                (ids["second"], ids["b"], 5),
                (ids["reversal"], ids["a"], -10),
                (ids["zero"], ids["a"], 0),
            }
            balances = (
                (
                    await db.execute(
                        text(
                            "SELECT branch_id, points_balance FROM customer_branch_balances"
                        )
                    )
                )
                .tuples()
                .all()
            )
            assert dict(balances) == {ids["a"]: 0, ids["b"]: 5}
            assert await db.scalar(text("SELECT points_balance FROM customers")) == 5
            assert (
                await db.scalar(
                    text("SELECT allow_cross_branch_redemption FROM loyalty_settings")
                )
                is True
            )
            rows = (
                (
                    await db.execute(
                        text("SELECT * FROM loyalty_transactions ORDER BY id")
                    )
                )
                .mappings()
                .all()
            )
            assert [
                {key: new[key] for key in old}
                for old, new in zip(original, rows, strict=True)
            ] == original
        await run_migration(name, "downgrade", PREVIOUS)
    await run_migration(name, "upgrade", REVISION)
    async with engine.begin() as db:
        await db.execute(
            text("""
            INSERT INTO rewards (id, merchant_id, name, reward_type, points_required)
            VALUES (gen_random_uuid(), :merchant, 'Fixture reward', 'FREE_ITEM', 5)
        """),
            ids,
        )
    assert "would discard rewards" in await run_migration(
        name, "downgrade", PREVIOUS, succeeds=False
    )
    assert REVISION in await run_migration(name, "current")


@pytest.mark.parametrize(
    ("incompatible", "reference"), [("branch", "reversal"), ("total", "customer")]
)
async def test_impossible_backfill_keeps_previous_schema_and_data(
    database, run_migration, sample_hash, incompatible, reference
):
    name, engine = database
    await run_migration(name, "upgrade", PREVIOUS)
    ids = await legacy_ledger(engine, sample_hash, incompatible=incompatible)
    failure = await run_migration(name, "upgrade", "head", succeeds=False)
    assert (
        "Cannot reconstruct loyalty branch balances" in failure
        and str(ids[reference]) in failure
    )
    assert PREVIOUS in await run_migration(name, "current")
    async with engine.connect() as db:
        assert await db.scalar(
            text("SELECT to_regclass('customer_branch_balances') IS NULL")
        )
        assert await db.scalar(text("SELECT count(*) FROM loyalty_transactions")) == 4
        assert await db.scalar(text("SELECT points_balance FROM customers")) == (
            6 if incompatible == "total" else 5
        )

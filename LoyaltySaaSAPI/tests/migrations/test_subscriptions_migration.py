from uuid import uuid4

import pytest
from sqlalchemy import text

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
PREVIOUS = "0009_wallet_marketing"
HEAD = "0023_wallet_promotion_channels"


async def test_populated_upgrade_and_disposable_round_trip(database, run_migration):
    name, engine = database
    await run_migration(name, "upgrade", PREVIOUS)
    ids = {
        key: uuid4()
        for key in ("merchant", "branch", "customer", "apple", "class", "google")
    }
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
            assert (
                await db.scalar(text("SELECT count(*) FROM subscription_payments")) == 0
            )
            defaults = (
                await db.execute(
                    text("""
                SELECT annual_base_price, semiannual_base_price, annual_extra_branch_price, semiannual_extra_branch_price,
                       auto_pricing_max_branches, default_trial_days FROM subscription_settings
            """)
                )
            ).one()
            assert defaults == (400, 250, 200, 150, 5, 14)
            assert (
                await db.scalar(text("SELECT registration_branch_id FROM customers"))
                == ids["branch"]
            )
            assert (
                await db.scalar(text("SELECT serial_number FROM apple_wallet_passes"))
                == "a" * 32
            )
            assert (
                await db.scalar(text("SELECT object_id FROM google_wallet_objects"))
                == "12.object-" + "c" * 32
            )
            assert (
                await db.scalar(text("SELECT class_ref FROM google_wallet_objects"))
                == ids["class"]
            )
            assert (
                await db.scalar(
                    text(
                        "SELECT count(*) FROM wallet_update_jobs WHERE status = 'PENDING'"
                    )
                )
                == 2
            )
        await run_migration(name, "downgrade", PREVIOUS)
    await run_migration(name, "upgrade", HEAD)
    async with engine.begin() as db:
        await db.execute(
            text("UPDATE subscription_settings SET default_trial_days = 21")
        )
    rejected = await run_migration(name, "downgrade", PREVIOUS, succeeds=False)
    assert "discard history or changed settings" in rejected


async def test_preserves_legacy_allocations_and_historical_payment(
    database, run_migration
):
    name, engine = database
    previous = "0013_email_change"
    await run_migration(name, "upgrade", previous)
    ids = {
        key: uuid4()
        for key in ("merchant", "first", "second", "admin", "period", "payment", "key")
    }
    async with engine.begin() as db:
        for sql in (
            "INSERT INTO merchants (id, name, slug, business_type) VALUES (:merchant, 'Legacy Store', 'legacy-store', 'Retail')",
            """INSERT INTO branches (id, merchant_id, name, address)
               VALUES (:first, :merchant, 'First', 'First address'), (:second, :merchant, 'Second', 'Second address')""",
            """INSERT INTO users (id, username, full_name, email, password_hash, role_id)
               SELECT :admin, 'migration-admin', 'Migration Admin', 'migration-admin@example.test', 'synthetic', id
               FROM roles WHERE name = 'SUPER_ADMIN'""",
            """INSERT INTO subscriptions (id, merchant_id, subscription_type, starts_at, expires_at, branch_count,
                       original_price, final_price, pricing_snapshot, created_by)
               VALUES (:period, :merchant, 'ANNUAL', '2026-12-24T09:00Z', '2027-12-24T09:00Z', 2,
                       600, 555, jsonb_build_object('currency', 'USD', 'branch_count', 2), :admin)""",
            """INSERT INTO subscription_branches (subscription_id, branch_id, merchant_id)
               VALUES (:period, :first, :merchant), (:period, :second, :merchant)""",
            """INSERT INTO subscription_payments (id, merchant_id, subscription_id, payment_type, payment_method,
                       original_amount, amount, paid_at, recorded_by, idempotency_key, request_fingerprint, pricing_snapshot)
               VALUES (:payment, :merchant, :period, 'NEW_SUBSCRIPTION', 'CASH', 600, 555, '2026-12-24T09:00Z',
                       :admin, :key, repeat('a',64), jsonb_build_object('currency', 'USD', 'branch_count', 2))""",
        ):
            await db.execute(text(sql), ids)
    for _ in range(2):
        await run_migration(name, "upgrade", "head")
        await engine.dispose()
        assert "No new upgrade operations" in await run_migration(name, "check")
        async with engine.connect() as db:
            allocations = (
                await db.execute(
                    text("""
                SELECT allocation.branch_id, allocation.starts_at = period.starts_at, allocation.expires_at = period.expires_at
                FROM subscription_branches allocation JOIN subscriptions period ON period.id = allocation.subscription_id
            """)
                )
            ).all()
            assert set(allocations) == {
                (ids["first"], True, True),
                (ids["second"], True, True),
            }
            row = (
                await db.execute(
                    text("""
                SELECT id, branch_id, batch_id, original_amount, amount, pricing_snapshot FROM subscription_payments
            """)
                )
            ).one()
            assert tuple(row) == (
                ids["payment"],
                None,
                None,
                600,
                555,
                {"currency": "USD", "branch_count": 2},
            )
        await run_migration(name, "downgrade", previous)

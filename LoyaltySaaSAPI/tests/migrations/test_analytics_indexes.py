import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import text

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
PREVIOUS = "0010_subscriptions"
INDEX_REVISION = "0011_analytics_indexes"


async def test_populated_index_upgrade_and_concurrent_round_trip(
    database, run_migration
):
    name, engine = database
    await run_migration(name, "upgrade", PREVIOUS)
    ids = {key: uuid4() for key in ("merchant", "branch", "person", "actor", "ledger")}
    async with engine.begin() as db:
        for sql in (
            "INSERT INTO merchants (id,name,slug,business_type) VALUES (:merchant,'Fixture','fixture','Retail')",
            "INSERT INTO branches (id,merchant_id,name,address) VALUES (:branch,:merchant,'Fixture','123 Fixture')",
            """INSERT INTO customers (id,merchant_id,registration_branch_id,full_name,phone)
               VALUES (:person,:merchant,:branch,'Fixture','+12025550111')""",
            """INSERT INTO users (id,username,email,full_name,role_id,password_hash)
               VALUES (:actor,'fixture-admin','fixture@example.com','Fixture','c9c30743-83a7-45da-8091-4cb1f7a10701','fake-hash')""",
            """INSERT INTO loyalty_transactions (id,merchant_id,branch_id,customer_id,actor_user_id,transaction_type,purchase_amount,
                        currency,points_delta,balance_before,balance_after,settings_snapshot,idempotency_key,request_hash)
               VALUES (:ledger,:merchant,:branch,:person,:actor,'EARN',17,'USD',0,0,0,'{}',:ledger,repeat('a',64))""",
            "INSERT INTO loyalty_transaction_allocations (merchant_id,transaction_id,branch_id,points_delta) VALUES (:merchant,:ledger,:branch,0)",
        ):
            await db.execute(text(sql), ids)
    await engine.dispose()
    await asyncio.gather(
        run_migration(name, "upgrade", INDEX_REVISION),
        run_migration(name, "upgrade", INDEX_REVISION),
    )
    for _ in range(2):
        await run_migration(name, "upgrade", "head")
        assert "No new upgrade operations" in await run_migration(name, "check")
        async with engine.connect() as db:
            assert (
                await db.execute(
                    text(
                        "SELECT id,customer_id,purchase_amount,currency FROM loyalty_transactions"
                    )
                )
            ).one() == (
                ids["ledger"],
                ids["person"],
                17,
                "USD",
            )
            assert (
                await db.scalar(
                    text("""
                SELECT count(*) FROM pg_index WHERE indisvalid AND indexrelid IN
                    ('ix_loyalty_transactions_reporting_date'::regclass, 'ix_loyalty_transactions_merchant_actor_date'::regclass)
            """)
                )
                == 2
            )
        await engine.dispose()
        await run_migration(name, "downgrade", PREVIOUS)
        async with engine.connect() as db:
            assert (
                await db.scalar(
                    text("SELECT to_regclass('ix_loyalty_transactions_reporting_date')")
                )
                is None
            )
            assert (
                await db.scalar(
                    text("SELECT count(*) FROM loyalty_transaction_allocations")
                )
                == 1
            )
        await engine.dispose()
        await run_migration(name, "upgrade", INDEX_REVISION)

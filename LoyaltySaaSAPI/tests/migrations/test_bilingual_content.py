import json
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.features.rewards.schema import RewardSnapshot

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
PREVIOUS = "0011_analytics_indexes"
REVISION = "0012_bilingual_content"


async def test_legacy_text_wallet_identity_and_reward_snapshot_survive_round_trip(
    database, run_migration
):
    name, engine = database
    await run_migration(name, "upgrade", PREVIOUS)
    ids = {
        key: uuid4()
        for key in (
            "merchant",
            "branch",
            "customer",
            "user",
            "reward",
            "ledger",
            "pass",
            "campaign",
            "job",
        )
    }
    params = {
        **ids,
        "snapshot": json.dumps(
            {
                "name": "قهوة",
                "description": None,
                "points_required": 1,
                "reward_type": "FREE_ITEM",
                "reward_value": None,
                "currency": None,
            }
        ),
    }
    async with engine.begin() as db:
        for statement in (
            "INSERT INTO merchants (id,name,slug,business_type) VALUES (:merchant,'متجر قديم','legacy','Retail')",
            "INSERT INTO branches (id,merchant_id,name,address) VALUES (:branch,:merchant,'فرع قديم','Old Street')",
            """INSERT INTO customers (id,merchant_id,registration_branch_id,full_name,phone)
               VALUES (:customer,:merchant,:branch,'Member','+12025550122')""",
            """INSERT INTO users (id,username,email,full_name,role_id,password_hash)
               VALUES (:user,'legacy-admin','legacy@example.test','Admin','c9c30743-83a7-45da-8091-4cb1f7a10701','fake-hash')""",
            """INSERT INTO rewards (id,merchant_id,name,points_required,reward_type)
               VALUES (:reward,:merchant,'قهوة',1,'FREE_ITEM')""",
            """INSERT INTO loyalty_transactions (id,merchant_id,branch_id,customer_id,actor_user_id,transaction_type,
                 points_delta,balance_before,balance_after,currency,settings_snapshot,idempotency_key,request_hash,reward_id,reward_snapshot)
               VALUES (:ledger,:merchant,:branch,:customer,:user,'REDEEM',-1,1,0,'USD','{}',:ledger,repeat('a',64),:reward,
                       CAST(:snapshot AS jsonb))""",
            """INSERT INTO loyalty_transaction_allocations (merchant_id,transaction_id,branch_id,points_delta)
               VALUES (:merchant,:ledger,:branch,-1)""",
            """INSERT INTO apple_wallet_passes (id,merchant_id,customer_id,serial_number,authentication_token)
               VALUES (:pass,:merchant,:customer,repeat('a',32),'synthetic')""",
            """INSERT INTO marketing_campaigns (id,merchant_id,created_by_user_id,title,message,target_type,status,execution_key,started_at)
               VALUES (:campaign,:merchant,:user,'Legacy Offer','Old terms','ALL_CUSTOMERS','SENDING',:job,now())""",
        ):
            await db.execute(text(statement), params)
        snapshot = await db.scalar(
            text("SELECT reward_snapshot FROM loyalty_transactions")
        )
        branding = await db.scalar(text("SELECT card_title FROM card_designs"))
    await engine.dispose()
    for _ in range(2):
        await run_migration(name, "upgrade", REVISION)
        async with engine.connect() as db:
            assert (
                await db.execute(text("SELECT id,name,name_ar,name_en FROM merchants"))
            ).one() == (
                ids["merchant"],
                "متجر قديم",
                None,
                None,
            )
            assert (
                await db.execute(
                    text(
                        "SELECT card_title,card_title_ar,card_title_en FROM card_designs"
                    )
                )
            ).one() == (
                branding,
                None,
                None,
            )
            assert (
                await db.execute(
                    text(
                        "SELECT serial_number,authentication_token FROM apple_wallet_passes"
                    )
                )
            ).one() == (
                "a" * 32,
                "synthetic",
            )
            stored = await db.scalar(
                text("SELECT reward_snapshot FROM loyalty_transactions")
            )
            assert stored == snapshot and "name_ar" not in stored
            parsed = RewardSnapshot.model_validate(stored)
            assert parsed.name == "قهوة" and parsed.name_ar is parsed.name_en is None
        await engine.dispose()
        await run_migration(name, "downgrade", PREVIOUS)
    await run_migration(name, "upgrade", REVISION)
    async with engine.begin() as db:
        for sql, error in (
            ("UPDATE rewards SET name_ar = 'قهوة'", "ck_rewards_name_translations"),
            (
                "UPDATE rewards SET name_ar = '   ', name_en = 'قهوة'",
                "ck_rewards_name_translations",
            ),
            (
                "UPDATE rewards SET name_ar = 'قهوة', name_en = 'Coffee'",
                "ck_rewards_name_translations",
            ),
            (
                "UPDATE marketing_campaigns SET title_ar = 'عرض', title_en = 'Legacy Offer'",
                "sending marketing campaign",
            ),
        ):
            with pytest.raises(IntegrityError, match=error):
                async with db.begin_nested():
                    await db.execute(text(sql))
        await db.execute(
            text(
                "UPDATE rewards SET name = 'Coffee', name_en = 'Coffee', name_ar = 'قهوة'"
            )
        )
        assert (
            await db.scalar(text("SELECT reward_snapshot FROM loyalty_transactions"))
            == snapshot
        )
    await engine.dispose()
    assert "discard persisted translations" in await run_migration(
        name, "downgrade", PREVIOUS, succeeds=False
    )
    assert REVISION in await run_migration(name, "current")
    await run_migration(name, "upgrade", "head")
    assert "No new upgrade operations" in await run_migration(name, "check")

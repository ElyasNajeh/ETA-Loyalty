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
            assert (
                await db.scalar(
                    text("SELECT proximity_notifications_enabled FROM customers")
                )
                is True
            )
            assert (
                await db.execute(
                    text(
                        "SELECT latitude, longitude, approach_locations, apple_proximity_enabled, google_proximity_enabled FROM branches"
                    )
                )
            ).one() == (31, 35, [], True, True)
        await run_migration(name, "downgrade", PREVIOUS)
    await run_migration(name, "upgrade", HEAD)
    async with engine.begin() as db:
        await db.execute(text("UPDATE merchants SET marketing_daily_limit=5"))
    result = await run_migration(name, "downgrade", PREVIOUS, succeeds=False)
    assert "discard campaign history or policies" in result

    async with engine.begin() as db:
        await db.execute(
            text("UPDATE customers SET proximity_notifications_enabled = false")
        )
    result = await run_migration(name, "downgrade", "0028_reactivation", succeeds=False)
    assert "preferences must be preserved before downgrade" in result
    async with engine.connect() as db:
        assert (
            await db.scalar(
                text("SELECT proximity_notifications_enabled FROM customers")
            )
            is False
        )
        assert (
            await db.scalar(text("SELECT serial_number FROM apple_wallet_passes"))
            == "a" * 32
        )


async def test_approach_upgrade_preserves_single_location_and_refuses_loss(
    database, run_migration
):
    name, engine = database
    previous = "0025_wallet_experience"
    await run_migration(name, "upgrade", previous)
    merchant, branch = uuid4(), uuid4()
    async with engine.begin() as db:
        await db.execute(
            text(
                "INSERT INTO merchants(id,name,slug,business_type) VALUES (:id,'Test','sample','Retail')"
            ),
            {"id": merchant},
        )
        await db.execute(
            text("""
            INSERT INTO branches(id,merchant_id,name,address,latitude,longitude,proximity_enabled,apple_proximity_enabled,google_proximity_enabled,proximity_radius,proximity_message,proximity_message_ar,proximity_message_en)
            VALUES (:id,:merchant,'Shop','Street',31,35,true,true,false,1000,'Nearby','بالقرب منك','Nearby')
        """),
            {"id": branch, "merchant": merchant},
        )
    await run_migration(name, "upgrade", "head")
    async with engine.begin() as db:
        result = await db.execute(
            text(
                "SELECT id,latitude,longitude,proximity_radius,apple_proximity_enabled,google_proximity_enabled,proximity_message_ar,approach_locations FROM branches"
            )
        )
        assert result.one() == (branch, 31, 35, 1000, True, False, "بالقرب منك", [])
        await db.execute(
            text(
                "UPDATE branches SET approach_locations=jsonb_build_array(jsonb_build_object('latitude',31.01,'longitude',35))"
            )
        )
    assert "discard configured approach" in await run_migration(
        name, "downgrade", previous, succeeds=False
    )
    async with engine.begin() as db:
        await db.execute(text("UPDATE branches SET approach_locations='[]'::jsonb"))
    await run_migration(name, "downgrade", previous)
    await run_migration(name, "upgrade", "head")
    assert "No new upgrade operations" in await run_migration(name, "check")


async def test_reward_activation_migration_refuses_to_choose_between_conflicts(
    database, run_migration
):
    name, engine = database
    previous = "0026_branch_approaches"
    await run_migration(name, "upgrade", previous)
    tenant = uuid4()
    async with engine.begin() as db:
        await db.execute(
            text(
                "INSERT INTO merchants(id,name,slug,business_type) VALUES (:id,'Test','voucher-shop','Retail')"
            ),
            {"id": tenant},
        )
        await db.execute(
            text("""
            INSERT INTO rewards(id,merchant_id,name,reward_type,points_required)
            VALUES (:a,:tenant,'First','FREE_ITEM',25), (:b,:tenant,'Other','FREE_ITEM',50)
        """),
            {"tenant": tenant, "a": uuid4(), "b": uuid4()},
        )
    assert "multiple active rewards" in await run_migration(
        name, "upgrade", "head", succeeds=False
    )
    async with engine.begin() as db:
        assert (
            await db.scalar(text("SELECT count(*) FROM rewards WHERE is_active")) == 2
        )
        await db.execute(text("UPDATE rewards SET is_active=false WHERE name='Other'"))
    await run_migration(name, "upgrade", "head")
    await run_migration(name, "check")
    async with engine.connect() as db:
        assert await db.scalar(text("SELECT count(*) FROM rewards")) == 2
        assert (
            await db.scalar(text("SELECT count(*) FROM rewards WHERE is_active")) == 1
        )


async def test_reactivation_migration_preserves_existing_birthday_schedule(
    database, run_migration
):
    from app.features.users.model import OWNER_ROLE

    name, engine = database
    previous = "0027_one_active_reward"
    await run_migration(name, "upgrade", previous)
    ids = {"merchant": uuid4(), "owner": uuid4(), "role": OWNER_ROLE}
    async with engine.begin() as db:
        await db.execute(
            text(
                "INSERT INTO merchants(id,name,slug,business_type) VALUES (:merchant,'Fixture','event-fixture','Retail')"
            ),
            ids,
        )
        await db.execute(
            text("""
            INSERT INTO users(id,merchant_id,username,email,full_name,password_hash,role_id)
            VALUES (:owner,:merchant,'festival','fixture@example.test','Fixture Owner','synthetic',:role)
        """),
            ids,
        )
        await db.execute(
            text("""
            INSERT INTO marketing_birthday_schedules(merchant_id,owner_id,enabled,days_before,local_time,message_ar,message_en,next_run_at)
            VALUES (:merchant,:owner,true,3,'10:25','مبروك','Happy birthday','2027-01-01T08:25:00+00')
        """),
            ids,
        )
    await run_migration(name, "upgrade", "head")
    async with engine.begin() as db:
        assert (
            await db.scalar(
                text("SELECT count(*) FROM marketing_reactivation_schedules")
            )
            == 0
        )
        assert (
            await db.execute(
                text("""
            SELECT enabled,days_before,local_time::text,message_ar,message_en FROM marketing_birthday_schedules
        """)
            )
        ).one() == (True, 3, "10:25:00", "مبروك", "Happy birthday")
    await run_migration(name, "downgrade", previous)
    await run_migration(name, "upgrade", "head")
    assert "No new upgrade operations" in await run_migration(name, "check")
    async with engine.begin() as db:
        await db.execute(
            text("""
            INSERT INTO marketing_reactivation_schedules(merchant_id,owner_id,local_time,message_ar,message_en,next_run_at)
            VALUES (:merchant,:owner,'09:00','مرحبًا','Come back',now())
        """),
            ids,
        )
        assert (
            await db.execute(
                text(
                    "SELECT enabled,inactivity_days FROM marketing_reactivation_schedules"
                )
            )
        ).one() == (False, 20)
    assert "discard reactivation" in await run_migration(
        name, "downgrade", previous, succeeds=False
    )

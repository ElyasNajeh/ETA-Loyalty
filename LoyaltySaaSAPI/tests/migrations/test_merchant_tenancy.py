from uuid import uuid4

import pytest
from sqlalchemy import text

from app.features.authorization.registry import ROLE_IDS, RoleName

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
PREVIOUS = "0002_administrative_identity"
HEAD = "0024_wallet_notification_title"


async def test_upgrade_preserves_existing_platform_account_and_valid_session(
    database, run_migration, sample_hash
):
    name, engine = database
    await run_migration(name, "upgrade", PREVIOUS)
    user_id, session_id = uuid4(), uuid4()
    async with engine.begin() as db:
        await db.execute(
            text(
                "INSERT INTO users (id, username, full_name, email, password_hash, role_id) "
                "VALUES (:id, 'platform', 'Test Platform', 'platform@example.com', :hash, :role)"
            ),
            {
                "id": user_id,
                "hash": sample_hash,
                "role": ROLE_IDS[RoleName.SUPER_ADMIN],
            },
        )
        await db.execute(
            text(
                "INSERT INTO auth_sessions (id, user_id, refresh_token_hash, expires_at) "
                "VALUES (:id, :user_id, repeat('1', 64), now() + interval '1 day')"
            ),
            {"id": session_id, "user_id": user_id},
        )
    await run_migration(name, "upgrade", "head")
    async with engine.connect() as db:
        user = (await db.execute(text("SELECT * FROM users"))).mappings().one()
        session = (
            (await db.execute(text("SELECT * FROM auth_sessions"))).mappings().one()
        )
        assert user["id"] == user_id and user["password_hash"] == sample_hash
        assert user["merchant_id"] is user["branch_id"] is None
        assert (
            session["id"] == session_id
            and session["user_id"] == user_id
            and session["revoked_at"] is None
        )
        assert session["refresh_token_hash"] == "1" * 64
    await run_migration(name, "downgrade", PREVIOUS)
    await run_migration(name, "upgrade", "head")
    assert HEAD in await run_migration(name, "current")
    assert "No new upgrade operations" in await run_migration(name, "check")


async def test_legacy_unassigned_owners_block_upgrade_without_mutation(
    database, run_migration, sample_hash
):
    name, engine = database
    await run_migration(name, "upgrade", PREVIOUS)
    user_id = uuid4()
    async with engine.begin() as db:
        await db.execute(
            text(
                "INSERT INTO users (id, username, full_name, email, password_hash, role_id) "
                "VALUES (:id, 'legacy', 'Legacy Test', 'legacy@example.com', :hash, :role)"
            ),
            {
                "id": user_id,
                "hash": sample_hash,
                "role": ROLE_IDS[RoleName.MERCHANT_OWNER],
            },
        )
        await db.execute(
            text(
                "INSERT INTO auth_sessions (id, user_id, refresh_token_hash, expires_at) "
                "VALUES (:id, :user_id, repeat('2', 64), now() + interval '1 day')"
            ),
            {"id": uuid4(), "user_id": user_id},
        )
    error = await run_migration(name, "upgrade", "head", succeeds=False)
    assert "unassigned Merchant Owners or Employees" in error
    assert PREVIOUS in await run_migration(name, "current")
    async with engine.connect() as db:
        assert await db.scalar(text("SELECT password_hash FROM users")) == sample_hash
        assert await db.scalar(text("SELECT revoked_at IS NULL FROM auth_sessions"))
        assert await db.scalar(text("SELECT to_regclass('merchants') IS NULL"))


async def test_downgrade_refuses_populated_merchants(database, run_migration):
    name, engine = database
    await run_migration(name, "upgrade", "0003_merchant_tenancy")
    merchant_id = uuid4()
    async with engine.begin() as db:
        await db.execute(
            text(
                "INSERT INTO merchants (id, name, business_type, slug) VALUES (:id, 'Legacy Shop', 'Retail', 'legacy-shop')"
            ),
            {"id": merchant_id},
        )
        await db.execute(
            text(
                "INSERT INTO branches (id, merchant_id, name, address) VALUES (:id, :merchant, 'Main', 'Test Street')"
            ),
            {"id": uuid4(), "merchant": merchant_id},
        )
    error = await run_migration(name, "downgrade", PREVIOUS, succeeds=False)
    assert "would discard tenant data or grants" in error
    async with engine.connect() as db:
        assert await db.scalar(text("SELECT id FROM merchants")) == merchant_id
        assert await db.scalar(text("SELECT count(*) FROM branches")) == 1

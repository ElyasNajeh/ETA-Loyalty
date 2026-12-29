import json
from uuid import UUID, uuid4

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text

from app.features.authorization.registry import PERMISSIONS, ROLE_IDS

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
REVISION = "0002_administrative_identity"
HEAD = "0024_wallet_notification_title"


async def test_fresh_upgrade_metadata_and_empty_downgrade(database, run_migration):
    name, engine = database
    assert HEAD in await run_migration(name, "heads")
    await run_migration(name, "upgrade", "head")
    await run_migration(name, "upgrade", "head")
    assert HEAD in await run_migration(name, "current")
    assert "No new upgrade operations" in await run_migration(name, "check")
    seed_roles = (
        ScriptDirectory.from_config(Config("alembic.ini"))
        .get_revision(REVISION)
        .module._seed_roles
    )
    async with engine.begin() as connection:
        await connection.run_sync(seed_roles)
        await connection.run_sync(seed_roles)
    async with engine.connect() as connection:
        assert await connection.scalar(
            text("SELECT to_regcollation('und-x-icu') IS NOT NULL")
        )
        roles = dict(
            (await connection.execute(text("SELECT name, id FROM roles")))
            .tuples()
            .all()
        )
        assert roles == ROLE_IDS
        assert set(
            await connection.scalars(text("SELECT code FROM permissions"))
        ) == set(PERMISSIONS)
    await run_migration(name, "downgrade", "0001_foundation")
    async with engine.begin() as connection:
        result = await connection.scalar(
            text(
                "INSERT INTO admins (username, email, password_hash) "
                "VALUES ('discard-fixture', 'fixture@example.com', 'synthetic') RETURNING id"
            )
        )
        assert result == 1
        await connection.rollback()
    await run_migration(name, "upgrade", "head")
    assert "No new upgrade operations" in await run_migration(name, "check")
    await run_migration(name, "downgrade", "base")
    async with engine.begin() as connection:
        assert await connection.scalar(text("SELECT to_regclass('users') IS NULL"))
        await connection.execute(text("CREATE TABLE admins (id integer PRIMARY KEY)"))
        await connection.execute(text("INSERT INTO admins VALUES (1)"))
    failure = await run_migration(name, "upgrade", "head", succeeds=False)
    assert "manual schema and password-hash review" in failure
    async with engine.connect() as connection:
        assert await connection.scalar(text("SELECT count(*) FROM admins")) == 1


async def test_legacy_requires_review_then_preserves_accounts_and_sessions(
    database,
    run_migration,
    sample_hash,
    tmp_path,
):
    name, engine = database
    await run_migration(name, "upgrade", "0001_foundation")
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO admins (id, username, email, password_hash) VALUES (7, 'Élodie', 'OWNER@example.com', :hash)"
            ),
            {"hash": sample_hash},
        )
        await connection.execute(
            text(
                "INSERT INTO auth_sessions (id, admin_id, token_hash, expires_at) "
                "VALUES (11, 7, repeat('a', 64), now() + interval '1 day')"
            )
        )
    failure = await run_migration(name, "upgrade", "head", succeeds=False)
    assert "explicit platform-role confirmation" in failure
    async with engine.connect() as connection:
        assert await connection.scalar(text("SELECT to_regclass('users') IS NULL"))
        assert await connection.scalar(text("SELECT id FROM admins")) == 7
        assert await connection.scalar(
            text("SELECT revoked_at IS NULL FROM auth_sessions")
        )

    review = tmp_path / "review.json"
    review.write_text(json.dumps({"7": "Verified Full Name"}), encoding="utf-8")
    await run_migration(
        name, "-x", f"legacy_platform_admin_names={review}", "upgrade", "head"
    )
    assert "No new upgrade operations" in await run_migration(name, "check")
    async with engine.connect() as connection:
        profile = (
            (
                await connection.execute(
                    text(
                        "SELECT users.*, roles.name AS role FROM users JOIN roles ON roles.id = users.role_id"
                    )
                )
            )
            .mappings()
            .one()
        )
        session = (
            (await connection.execute(text("SELECT * FROM auth_sessions")))
            .mappings()
            .one()
        )
        assert profile["id"] == UUID("00000000-0000-4000-8001-000000000007")
        assert (
            profile["username"] == "élodie" and profile["email"] == "owner@example.com"
        )
        assert (
            profile["full_name"] == "Verified Full Name"
            and profile["role"] == "SUPER_ADMIN"
        )
        assert profile["password_hash"] == sample_hash
        assert session["user_id"] == profile["id"] and session["revoked_at"] is not None
        assert (
            session["refresh_token_hash"] == "a" * 64
            and session["last_used_at"] == session["created_at"]
        )
    failure = await run_migration(name, "downgrade", "0001_foundation", succeeds=False)
    assert "would lose administrative identity or session data" in failure
    assert HEAD in await run_migration(name, "current")


async def test_incompatible_legacy_hash_is_not_changed(
    database, run_migration, tmp_path
):
    name, engine = database
    await run_migration(name, "upgrade", "0001_foundation")
    legacy_hash = "$2b$12$unconverted-fixture"
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO admins (id, username, email, password_hash) VALUES (1, 'legacy', 'legacy@example.com', :hash)"
            ),
            {"hash": legacy_hash},
        )
    review = tmp_path / f"{uuid4().hex}.json"
    review.write_text('{"1":"Verified Name"}', encoding="utf-8")
    result = await run_migration(
        name,
        "-x",
        f"legacy_platform_admin_names={review}",
        "upgrade",
        "head",
        succeeds=False,
    )
    assert "requires an approved migration or recovery plan" in result
    async with engine.connect() as connection:
        assert (
            await connection.scalar(text("SELECT password_hash FROM admins"))
            == legacy_hash
        )

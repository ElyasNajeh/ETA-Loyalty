from uuid import UUID

import pytest
from sqlalchemy import select, text

from app.features.auth import email_change
from app.features.auth.model import EmailChangeChallenge
from app.features.authorization.registry import RoleName
from app.features.users.model import User

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_email_challenge_round_trip_preserves_existing_account_and_session(
    database,
    run_migration,
    factory,
    browser,
    make_user,
    login,
    monkeypatch,
):
    name, engine = database
    await run_migration(name, "downgrade", "0012_bilingual_content")
    account = await make_user("existing-email-account", role=RoleName.SUPER_ADMIN)
    await run_migration(name, "upgrade", "head")
    assert "No new upgrade operations" in await run_migration(name, "check")
    monkeypatch.setattr(email_change.brevo, "configured", lambda: True)

    async def accepted(*args):
        return "accepted"

    monkeypatch.setattr(email_change.brevo, "send_code", accepted)
    async with browser() as client:
        identity = (await login(client, account.username)).json()
        response = await client.post(
            "/api/v1/auth/me/email-verification",
            json={"email": "replacement@example.com", "language": "en"},
        )
        assert response.status_code == 202
        async with factory() as db:
            assert await db.scalar(select(EmailChangeChallenge.challenge_id)) == UUID(
                response.json()["challenge_id"]
            )
        await run_migration(name, "downgrade", "0012_bilingual_content")
        async with engine.connect() as db:
            assert await db.scalar(
                text("SELECT to_regclass('email_change_challenges') IS NULL")
            )
            assert (
                await db.scalar(select(User.email).where(User.id == account.id))
                == account.email
            )
        await run_migration(name, "upgrade", "head")
        await engine.dispose()
        assert (await client.get("/api/v1/auth/me")).json() == identity
        async with factory() as db:
            assert await db.scalar(select(EmailChangeChallenge)) is None

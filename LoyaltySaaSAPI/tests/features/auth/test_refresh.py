import asyncio
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from sqlalchemy import select

from app.core.security import create_token, verify_token
from app.features.auth.model import AuthSession

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
REFRESH = "/api/v1/auth/refresh"


async def test_rotation_and_replay_revoke_only_affected_session(
    browser, factory, make_user, login
):
    await make_user("member")
    async with browser() as first, browser() as replay, browser() as other:
        assert (await login(first, "member")).status_code == 200
        assert (await login(other, "member")).status_code == 200
        old = first.cookies["refresh_token"]
        new_response = await first.post(REFRESH)
        assert new_response.status_code == 200
        assert first.cookies["refresh_token"] != old
        assert (
            verify_token(first.cookies["refresh_token"], "refresh").refresh_generation
            == 1
        )
        new_expiration = jwt.decode(
            first.cookies["refresh_token"], options={"verify_signature": False}
        )["exp"]
        assert (
            new_expiration
            == jwt.decode(old, options={"verify_signature": False})["exp"]
        )
        replay.cookies.set("refresh_token", old)
        assert (await replay.post(REFRESH)).status_code == 401
        assert (await first.get("/api/v1/auth/me")).status_code == 401
        assert (await first.post(REFRESH)).status_code == 401
        assert (await other.get("/api/v1/auth/me")).status_code == 200
    claims = verify_token(old, "refresh")
    async with factory() as db:
        session = await db.scalar(
            select(AuthSession).where(AuthSession.id == claims.session_id)
        )
        assert session.refresh_generation == 1 and session.revoked_at is not None
        assert session.last_used_at >= session.created_at.replace(microsecond=0)


async def test_concurrent_refresh_has_one_winner_and_revokes_the_family(
    browser, make_user, login
):
    await make_user("member")
    async with browser() as first, browser() as second:
        assert (await login(first, "member")).status_code == 200
        second.cookies.update(first.cookies)
        responses = await asyncio.gather(first.post(REFRESH), second.post(REFRESH))
        assert sorted(response.status_code for response in responses) == [200, 401]
        winner = first if responses[0].status_code == 200 else second
        assert (await winner.get("/api/v1/auth/me")).status_code == 401
        assert (await winner.post(REFRESH)).status_code == 401


async def test_untrusted_origin_and_mismatched_token_do_not_rotate(
    browser, make_user, login
):
    first = await make_user("one")
    second = await make_user("two")
    async with browser() as client, browser() as mismatch:
        assert (await login(client, "one")).status_code == 200
        original = client.cookies["refresh_token"]
        claims = verify_token(original, "refresh")
        assert claims.user_id == first.id
        expires = datetime.now(timezone.utc) + timedelta(minutes=5)
        mismatch.cookies.set(
            "refresh_token",
            create_token(
                second.id, claims.session_id, expires, "refresh", refresh_generation=0
            ),
        )
        assert (await mismatch.post(REFRESH)).status_code == 401
        mismatch.cookies.set(
            "refresh_token",
            create_token(
                first.id, claims.session_id, expires, "refresh", refresh_generation=0
            ),
        )
        assert (await mismatch.post(REFRESH)).status_code == 401
        assert (
            await client.post(REFRESH, headers={"Origin": "https://untrusted.example"})
        ).status_code == 403
        assert client.cookies["refresh_token"] == original
        assert (await client.post(REFRESH)).status_code == 200

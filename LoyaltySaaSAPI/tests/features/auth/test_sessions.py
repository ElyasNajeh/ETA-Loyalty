from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, update

from app.core.security import create_token, verify_token
from app.features.auth.model import AuthSession

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
AUTH = "/api/v1/auth"


async def test_logout_is_idempotent_device_scoped_and_immediate(
    browser, make_user, login
):
    await make_user("member")
    async with browser() as one, browser() as two, browser() as replay:
        assert (await login(one, "member")).status_code == 200
        assert (await login(two, "member")).status_code == 200
        replay.cookies.update(one.cookies)
        result = await one.post(f"{AUTH}/logout")
        assert (
            result.status_code == 204
            and len(result.headers.get_list("set-cookie")) == 2
        )
        assert (await one.post(f"{AUTH}/logout")).status_code == 204
        assert (await replay.get(f"{AUTH}/me")).status_code == 401
        assert (await replay.post(f"{AUTH}/refresh")).status_code == 401
        assert (await two.get(f"{AUTH}/me")).status_code == 200


async def test_logout_all_revokes_multiple_devices(browser, make_user, login):
    await make_user("member")
    async with browser() as one, browser() as two, browser() as old:
        assert (await login(one, "member")).status_code == 200
        assert (await login(two, "member")).status_code == 200
        old.cookies.update(one.cookies)
        assert (
            verify_token(one.cookies["access_token"], "access").session_id
            != verify_token(
                two.cookies["access_token"],
                "access",
            ).session_id
        )
        assert (await one.post(f"{AUTH}/logout-all")).status_code == 204
        for device in (two, old):
            assert (await device.get(f"{AUTH}/me")).status_code == 401
            assert (await device.post(f"{AUTH}/refresh")).status_code == 401


async def test_expired_database_session_and_wrong_ownership(
    browser, factory, make_user, login
):
    await make_user("member")
    other = await make_user("other")
    async with browser() as one, browser() as attacker:
        assert (await login(one, "member")).status_code == 200
        claims = verify_token(one.cookies["access_token"], "access")
        mismatch = create_token(
            other.id,
            claims.session_id,
            datetime.now(timezone.utc) + timedelta(minutes=1),
            "access",
        )
        attacker.cookies.set("access_token", mismatch)
        assert (await attacker.get(f"{AUTH}/me")).status_code == 401
        async with factory.begin() as db:
            await db.execute(
                update(AuthSession)
                .where(AuthSession.id == claims.session_id)
                .values(expires_at=func.now())
            )
        assert (await one.get(f"{AUTH}/me")).status_code == 401
        assert (await one.post(f"{AUTH}/refresh")).status_code == 401

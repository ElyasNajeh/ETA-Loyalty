import pytest

from app.features.auth import password_change

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

AUTH = "/api/v1/auth"
UPDATE = {
    "current_password": "initial test password",
    "new_password": "another test password",
    "password_confirmation": "another test password",
}


async def test_password_change_validates_and_revokes_every_session(
    browser, make_user, login
):
    await make_user("member")
    async with browser() as first, browser() as second, browser() as stale:
        assert (await login(first, "member")).status_code == 200
        assert (await login(second, "member")).status_code == 200
        stale.cookies.update(first.cookies)
        assert (
            await first.put(
                f"{AUTH}/password", json={**UPDATE, "current_password": "wrong"}
            )
        ).status_code == 403
        assert (
            await first.put(
                f"{AUTH}/password",
                json={**UPDATE, "password_confirmation": "different password"},
            )
        ).status_code == 422
        assert (
            await first.put(
                f"{AUTH}/password", json={**UPDATE, "new_password": "short"}
            )
        ).status_code == 422
        assert (await first.put(f"{AUTH}/password", json=UPDATE)).status_code == 204
        for device in (second, stale):
            assert (await device.get(f"{AUTH}/me")).status_code == 401
            assert (await device.post(f"{AUTH}/refresh")).status_code == 401
        assert (await login(first, "member")).status_code == 401
        assert (await login(first, "member", UPDATE["new_password"])).status_code == 200


async def test_password_and_revocation_roll_back_together(
    browser, make_user, login, monkeypatch
):
    await make_user("member")
    revoke = password_change.revoke_user_sessions

    async def fail_after_write(db, user_id):
        await revoke(db, user_id)
        raise RuntimeError("synthetic transaction failure")

    monkeypatch.setattr(password_change, "revoke_user_sessions", fail_after_write)
    async with browser() as first, browser() as second:
        assert (await login(first, "member")).status_code == 200
        assert (await first.put(f"{AUTH}/password", json=UPDATE)).status_code == 500
        assert (await first.get(f"{AUTH}/me")).status_code == 200
        assert (
            await login(second, "member", UPDATE["new_password"])
        ).status_code == 401
        assert (await login(second, "member")).status_code == 200

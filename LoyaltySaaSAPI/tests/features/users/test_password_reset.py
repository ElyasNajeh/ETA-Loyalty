import pytest

from app.features.authorization.registry import RoleName
from app.features.users import service

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
PASSWORD = {
    "new_password": "another test password",
    "password_confirmation": "another test password",
}


async def test_owner_password_reset_is_role_scoped_and_revokes_tokens(
    browser, make_user, login
):
    owner = await make_user("owner", role=RoleName.MERCHANT_OWNER)
    platform = await make_user("platform", role=RoleName.SUPER_ADMIN)
    employee = await make_user("employee")
    url = f"/api/v1/merchant-owners/{owner.id}/password"
    async with browser() as owner_client, browser() as operator:
        assert (await login(owner_client, "owner")).status_code == 200
        assert (await owner_client.put(url, json=PASSWORD)).status_code == 403
        assert (await login(operator, "platform")).status_code == 200
        for target in (platform, employee):
            assert (
                await operator.put(
                    f"/api/v1/merchant-owners/{target.id}/password", json=PASSWORD
                )
            ).status_code == 404
        result = await operator.put(url, json=PASSWORD)
        assert result.status_code == 204 and result.text == ""
        assert (await owner_client.get("/api/v1/auth/me")).status_code == 401
        assert (await owner_client.post("/api/v1/auth/refresh")).status_code == 401
        assert (await login(owner_client, "owner")).status_code == 401
        assert (
            await login(owner_client, "owner", PASSWORD["new_password"])
        ).status_code == 200


async def test_admin_reset_and_session_revocation_roll_back_together(
    browser, make_user, login, monkeypatch
):
    owner = await make_user("owner", role=RoleName.MERCHANT_OWNER)
    await make_user("platform", role=RoleName.SUPER_ADMIN)
    revoke = service.revoke_user_sessions

    async def fail_after_update(db, user_id):
        await revoke(db, user_id)
        raise RuntimeError("synthetic transaction failure")

    monkeypatch.setattr(service, "revoke_user_sessions", fail_after_update)
    async with browser() as one, browser() as platform:
        assert (await login(one, "owner")).status_code == 200
        assert (await login(platform, "platform")).status_code == 200
        assert (
            await platform.put(
                f"/api/v1/merchant-owners/{owner.id}/password", json=PASSWORD
            )
        ).status_code == 500
        assert (await one.get("/api/v1/auth/me")).status_code == 200
        assert (await login(one, "owner", PASSWORD["new_password"])).status_code == 401
        assert (await login(one, "owner")).status_code == 200

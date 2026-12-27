import pytest

from app.features.authorization.registry import RoleName

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_deactivation_revokes_all_devices_and_reactivation_does_not_restore(
    browser, make_user, login
):
    await make_user("platform", role=RoleName.SUPER_ADMIN)
    owner = await make_user("owner", role=RoleName.MERCHANT_OWNER)
    url = f"/api/v1/merchant-owners/{owner.id}/status"
    async with (
        browser() as operator,
        browser() as one,
        browser() as two,
        browser() as fresh,
    ):
        assert (await login(operator, "platform")).status_code == 200
        assert (await login(one, "owner")).status_code == 200
        assert (await login(two, "owner")).status_code == 200
        assert (await operator.put(url, json={"is_active": False})).json()[
            "is_active"
        ] is False
        assert (await login(fresh, "owner")).status_code == 401
        assert (await operator.put(url, json={"is_active": True})).json()[
            "is_active"
        ] is True
        for device in (one, two):
            assert (await device.get("/api/v1/auth/me")).status_code == 401
            assert (await device.post("/api/v1/auth/refresh")).status_code == 401
        assert (await login(fresh, "owner")).status_code == 200

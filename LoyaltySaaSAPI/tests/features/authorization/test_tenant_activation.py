import asyncio

import pytest

from app.features.auth import service as auth
from app.features.authorization.registry import RoleName
from app.features.branches import service as branch_service
from app.features.merchants import service as merchant_service
from app.features.users import employee_service, service as user_service

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
AUTH = "/api/v1/auth"


@pytest.mark.parametrize("role", [RoleName.MERCHANT_OWNER, RoleName.SUPER_ADMIN])
async def test_revoked_admin_session_cannot_finish_an_in_flight_password_reset(
    browser,
    make_tenant,
    make_user,
    login,
    monkeypatch,
    sample_hash,
    role,
):
    tenant = await make_tenant()
    if role == RoleName.MERCHANT_OWNER:
        administrator = await make_user("acting-owner", role=role, tenant=tenant)
        target = await make_user("cashier", tenant=tenant)
        module = employee_service
        path = f"/api/v1/my/employees/{target.id}/password"
    else:
        administrator = await make_user("platform", role=role)
        target = await make_user(
            "target-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant
        )
        module = user_service
        path = f"/api/v1/merchant-owners/{target.id}/password"

    authenticated = asyncio.Event()
    release = asyncio.Event()

    async def hash_after_logout(password):
        authenticated.set()
        await asyncio.wait_for(release.wait(), 5)
        return sample_hash

    async with browser() as actor, browser() as logout, browser() as employee:
        assert (await login(actor, administrator.username)).status_code == 200
        assert (await login(employee, target.username)).status_code == 200
        logout.cookies.update(actor.cookies)
        monkeypatch.setattr(module, "hash_password", hash_after_logout)
        data = {
            "new_password": "another test password",
            "password_confirmation": "another test password",
        }
        async with asyncio.TaskGroup() as tasks:
            in_flight = tasks.create_task(actor.put(path, json=data))
            try:
                await asyncio.wait_for(authenticated.wait(), 5)
                assert (await logout.post(f"{AUTH}/logout")).status_code == 204
            finally:
                release.set()
        assert in_flight.result().status_code == 401
        assert (await employee.get(f"{AUTH}/me")).status_code == 200


async def test_status_preserves_independent_account_branch_and_tenant_state(
    browser, make_tenant, make_user, login
):
    one, other = await make_tenant("First"), await make_tenant("Second")
    merchant, branches = one
    await make_user("platform", role=RoleName.SUPER_ADMIN)
    await make_user("owner", role=RoleName.MERCHANT_OWNER, tenant=one)
    await make_user("branch-one", tenant=one)
    await make_user("branch-two", tenant=one, branch_index=1)
    await make_user("disabled", tenant=one, active=False)
    await make_user("outsider", tenant=other)
    merchant_status = f"/api/v1/merchants/{merchant.id}/status"
    first_branch = f"/api/v1/merchants/{merchant.id}/branches/{branches[0].id}/status"
    second_branch = f"/api/v1/merchants/{merchant.id}/branches/{branches[1].id}/status"
    async with (
        browser() as platform,
        browser() as owner,
        browser() as first,
        browser() as second,
        browser() as outsider,
    ):
        for client, name in (
            (platform, "platform"),
            (owner, "owner"),
            (first, "branch-one"),
            (second, "branch-two"),
            (outsider, "outsider"),
        ):
            assert (await login(client, name)).status_code == 200
        assert (
            await platform.put(first_branch, json={"is_active": False})
        ).status_code == 200
        assert (await first.get(f"{AUTH}/me")).status_code == 401
        assert (await first.post(f"{AUTH}/refresh")).status_code == 401
        assert (await login(first, "branch-one")).status_code == 401
        assert (await owner.get(f"{AUTH}/me")).status_code == 200
        assert (await second.get(f"{AUTH}/me")).status_code == 200
        assert (
            await platform.put(first_branch, json={"is_active": True})
        ).status_code == 200
        assert (await first.get(f"{AUTH}/me")).status_code == 401
        assert (await login(first, "branch-one")).status_code == 200
        assert (
            await platform.put(second_branch, json={"is_active": False})
        ).status_code == 200
        assert (
            await platform.put(merchant_status, json={"is_active": False})
        ).status_code == 200
        for affected in (owner, first, second):
            assert (await affected.get(f"{AUTH}/me")).status_code == 401
            assert (await affected.post(f"{AUTH}/refresh")).status_code == 401
        assert (await login(owner, "owner")).status_code == 401
        assert (await outsider.get(f"{AUTH}/me")).status_code == 200
        assert (
            await platform.put(merchant_status, json={"is_active": True})
        ).status_code == 200
        assert (await owner.get(f"{AUTH}/me")).status_code == 401
        assert (await first.get(f"{AUTH}/me")).status_code == 401
        assert (await login(owner, "owner")).status_code == 200
        assert (await login(first, "branch-one")).status_code == 200
        assert (await login(second, "branch-two")).status_code == 401
        assert (await login(second, "disabled")).status_code == 401


async def test_login_wins_lock_then_merchant_deactivation_revokes_it(
    browser, make_tenant, make_user, login, monkeypatch
):
    tenant = await make_tenant()
    merchant, _ = tenant
    await make_user("platform", role=RoleName.SUPER_ADMIN)
    await make_user("concurrent", tenant=tenant)
    scoped, deactivate_started, resume = (
        asyncio.Event(),
        asyncio.Event(),
        asyncio.Event(),
    )
    original_scope, original_merchant = (
        auth.lock_active_scope,
        merchant_service.lock_merchant,
    )

    async def pause_login(db, merchant_id, branch_id):
        result = await original_scope(db, merchant_id, branch_id)
        if merchant_id == merchant.id:
            scoped.set()
            await resume.wait()
        return result

    async def observe_deactivation(*args, **kwargs):
        deactivate_started.set()
        return await original_merchant(*args, **kwargs)

    async with browser() as platform, browser() as device:
        assert (await login(platform, "platform")).status_code == 200
        monkeypatch.setattr(auth, "lock_active_scope", pause_login)
        monkeypatch.setattr(merchant_service, "lock_merchant", observe_deactivation)
        async with asyncio.TaskGroup() as tasks:
            login_task = tasks.create_task(login(device, "concurrent"))
            try:
                await asyncio.wait_for(scoped.wait(), timeout=5)
                disable = tasks.create_task(
                    platform.put(
                        f"/api/v1/merchants/{merchant.id}/status",
                        json={"is_active": False},
                    )
                )
                await asyncio.wait_for(deactivate_started.wait(), timeout=5)
                assert not disable.done()
            finally:
                resume.set()
        assert login_task.result().status_code == 200
        assert disable.result().status_code == 200
        assert (await device.get(f"{AUTH}/me")).status_code == 401
        assert (await device.post(f"{AUTH}/refresh")).status_code == 401


async def test_branch_deactivation_wins_lock_and_blocks_refresh(
    browser, make_tenant, make_user, login, monkeypatch
):
    tenant = await make_tenant()
    merchant, branches = tenant
    await make_user("platform", role=RoleName.SUPER_ADMIN)
    await make_user("concurrent", tenant=tenant)
    deactivating, refresh_started, resume = (
        asyncio.Event(),
        asyncio.Event(),
        asyncio.Event(),
    )
    original_revoke = branch_service.revoke_scope_sessions
    original_lock = auth.lock_live_session

    async def pause_revoke(*args, **kwargs):
        deactivating.set()
        await resume.wait()
        await original_revoke(*args, **kwargs)

    async def observe_refresh(*args, **kwargs):
        refresh_started.set()
        return await original_lock(*args, **kwargs)

    async with browser() as platform, browser() as device:
        assert (await login(platform, "platform")).status_code == 200
        assert (await login(device, "concurrent")).status_code == 200
        monkeypatch.setattr(branch_service, "revoke_scope_sessions", pause_revoke)
        monkeypatch.setattr(auth, "lock_live_session", observe_refresh)
        async with asyncio.TaskGroup() as tasks:
            disable = tasks.create_task(
                platform.put(
                    f"/api/v1/merchants/{merchant.id}/branches/{branches[0].id}/status",
                    json={"is_active": False},
                )
            )
            try:
                await asyncio.wait_for(deactivating.wait(), timeout=5)
                refresh = tasks.create_task(device.post(f"{AUTH}/refresh"))
                await asyncio.wait_for(refresh_started.wait(), timeout=5)
                assert not refresh.done()
            finally:
                resume.set()
        assert disable.result().status_code == 200
        assert refresh.result().status_code == 401
        assert (await device.get(f"{AUTH}/me")).status_code == 401

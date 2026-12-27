from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, event, update
from sqlalchemy.exc import IntegrityError

from app.features.auth.dependency import get_active_user
from app.features.authorization import registry
from app.features.authorization.dependency import require_permissions, require_roles
from app.features.authorization.model import Permission, UserPermission
from app.features.authorization.registry import ROLE_IDS, PermissionDefinition, RoleName
from app.features.users.model import User

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_employee_grant_and_revocation_are_effective_with_same_access_token(
    browser,
    factory,
    make_tenant,
    make_user,
    login,
    monkeypatch,
):
    tenant = await make_tenant()
    grantor = await make_user("owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    employee = await make_user("employee", tenant=tenant)
    code = "fixture.read"
    monkeypatch.setattr(
        registry, "PERMISSIONS", {code: PermissionDefinition("Test only")}
    )
    permission_id = uuid4()
    async with factory.begin() as db:
        db.add(Permission(id=permission_id, code=code, name="Test only"))
    async with browser() as client:
        assert (await login(client, "employee")).status_code == 200
        access = client.cookies["access_token"]
        require_read = require_permissions(code)
        async with factory() as db:
            principal = await get_active_user(access, db)
            assert principal.profile.permissions == []
            with pytest.raises(HTTPException, match="Insufficient"):
                require_read(principal)
        async with factory.begin() as db:
            db.add(
                UserPermission(
                    user_id=employee.id,
                    permission_id=permission_id,
                    granted_by=grantor.id,
                )
            )
        with pytest.raises(IntegrityError):
            async with factory.begin() as db:
                db.add(
                    UserPermission(
                        user_id=employee.id,
                        permission_id=permission_id,
                        granted_by=grantor.id,
                    )
                )
        with pytest.raises(IntegrityError):
            async with factory.begin() as db:
                await db.execute(delete(User).where(User.id == grantor.id))
        selects = []

        def observed_select(conn, cursor, statement, parameters, context, executemany):
            if statement.lstrip().startswith("SELECT"):
                selects.append(statement)

        engine = factory.kw["bind"].sync_engine
        event.listen(engine, "before_cursor_execute", observed_select)
        try:
            async with factory() as db:
                principal = await get_active_user(access, db)
        finally:
            event.remove(engine, "before_cursor_execute", observed_select)
        assert len(selects) == 1
        assert require_read(principal).profile.permissions == [code]
        for policy in (
            require_roles(RoleName.SUPER_ADMIN),
            require_roles(),
            require_permissions(),
        ):
            with pytest.raises(HTTPException, match="Insufficient"):
                policy(principal)
        async with factory.begin() as db:
            await db.execute(
                delete(UserPermission).where(UserPermission.user_id == employee.id)
            )
        async with factory() as db:
            with pytest.raises(HTTPException, match="Insufficient"):
                require_read(await get_active_user(access, db))
        assert (await client.get("/api/v1/auth/me")).json()["permissions"] == []


async def test_current_role_checked_again_after_database_change(
    browser, factory, make_tenant, make_user, login
):
    user = await make_user("operator", role=RoleName.SUPER_ADMIN)
    merchant, branches = await make_tenant()
    async with browser() as client:
        assert (await login(client, "operator")).status_code == 200
        assert (await client.get("/api/v1/merchant-owners")).status_code == 200
        async with factory.begin() as db:
            await db.execute(
                update(User)
                .where(User.id == user.id)
                .values(
                    role_id=ROLE_IDS[RoleName.EMPLOYEE],
                    merchant_id=merchant.id,
                    branch_id=branches[0].id,
                )
            )
        assert (await client.get("/api/v1/auth/me")).json()["role"] == "EMPLOYEE"
        assert (await client.get("/api/v1/merchant-owners")).status_code == 403

from uuid import uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.features.authorization.registry import RoleName
from app.features.users.model import User

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_database_prevents_cross_merchant_and_duplicate_ownership(
    factory, make_tenant, make_user
):
    one, other = await make_tenant("First"), await make_tenant("Second")
    first, branches = one
    _, foreign = other
    employee = await make_user("employee", tenant=one)
    await make_user("owner", role=RoleName.MERCHANT_OWNER, tenant=one)
    platform = await make_user("platform", role=RoleName.SUPER_ADMIN)
    with pytest.raises(IntegrityError, match="fk_users_merchant_branch"):
        async with factory.begin() as db:
            await db.execute(
                update(User)
                .where(User.id == employee.id)
                .values(branch_id=foreign[0].id)
            )
    with pytest.raises(IntegrityError, match="ck_users_role_scope"):
        async with factory.begin() as db:
            await db.execute(
                update(User).where(User.id == employee.id).values(branch_id=None)
            )
    with pytest.raises(IntegrityError, match="ck_users_role_scope"):
        async with factory.begin() as db:
            await db.execute(
                update(User).where(User.id == platform.id).values(merchant_id=first.id)
            )
    with pytest.raises(IntegrityError, match="uq_users_primary_merchant_owner"):
        await make_user(
            f"duplicate-{uuid4().hex}", role=RoleName.MERCHANT_OWNER, tenant=one
        )
    async with factory() as db:
        assert (
            await db.scalar(select(User.branch_id).where(User.id == employee.id))
            == branches[0].id
        )

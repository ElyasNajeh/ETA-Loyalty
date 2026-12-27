from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.features.authorization.registry import ROLE_IDS, RoleName
from app.features.users.model import User

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_constraints_and_rollback(factory, make_user, make_tenant, sample_hash):
    existing = await make_user("Élodie", tenant=await make_tenant(subscribed=False))
    for name, email, role_id in (
        ("ÉLODIE", "other@example.com", existing.role_id),
        ("other", existing.email.upper(), existing.role_id),
        ("other", "other@example.com", uuid4()),
        ("   ", "other@example.com", existing.role_id),
    ):
        with pytest.raises(IntegrityError):
            async with factory.begin() as db:
                db.add(
                    User(
                        username=name,
                        full_name="Other",
                        email=email,
                        role_id=role_id,
                        password_hash=sample_hash,
                        merchant_id=existing.merchant_id,
                        branch_id=existing.branch_id,
                    )
                )
    async with factory() as db:
        async with db.begin():
            db.add(
                User(
                    username="rollback",
                    full_name="Rolled Back",
                    email="rollback@example.com",
                    role_id=ROLE_IDS[RoleName.EMPLOYEE],
                    password_hash=sample_hash,
                    merchant_id=existing.merchant_id,
                    branch_id=existing.branch_id,
                )
            )
            await db.flush()
            await db.rollback()
        assert await db.scalar(select(func.count()).select_from(User)) == 1

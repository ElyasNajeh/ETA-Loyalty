from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.auth.dependency import UserSession
from app.features.auth.sessions import authentication_failed, lock_live_session
from app.features.branches.model import Branch
from app.features.loyalty.model import LoyaltySettings
from app.features.merchants.model import Merchant
from app.features.merchants.schema import EmployeeWorkspaceNames, WorkspaceDisplayName
from app.features.subscriptions.access import require_coverage
from app.features.users.model import EMPLOYEE_ROLE


async def lock_employee_branding_scope(
    db: AsyncSession, actor: UserSession
) -> tuple[UUID, UUID]:
    current = await lock_live_session(db, actor.claims, read=True)
    if current is None:
        raise authentication_failed()
    user, _ = current
    if (
        user.role_id != EMPLOYEE_ROLE
        or user.merchant_id is None
        or user.branch_id is None
    ):
        raise HTTPException(403, "Insufficient authorization.")
    await require_coverage(db, user.merchant_id, user.branch_id)
    return user.merchant_id, user.branch_id


async def read_employee_workspace_names(
    db: AsyncSession, actor: UserSession
) -> EmployeeWorkspaceNames:
    async with db.begin():
        merchant_id, branch_id = await lock_employee_branding_scope(db, actor)
        merchant, branch, program_type = (
            await db.execute(
                select(Merchant, Branch, LoyaltySettings.program_type)
                .join(Branch, Branch.merchant_id == Merchant.id)
                .join(LoyaltySettings, LoyaltySettings.merchant_id == Merchant.id)
                .where(Merchant.id == merchant_id, Branch.id == branch_id),
            )
        ).one()
        return EmployeeWorkspaceNames(
            merchant=WorkspaceDisplayName.model_validate(
                merchant, from_attributes=True
            ),
            branch=WorkspaceDisplayName.model_validate(branch, from_attributes=True),
            program_type=program_type,
        )

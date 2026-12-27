from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import TokenClaims
from app.features.auth.dependency import UserSession
from app.features.auth.model import AuthSession
from app.features.auth.sessions import (
    authentication_failed,
    live_session_conditions,
    lock_live_session,
)
from app.features.authorization import registry
from app.features.authorization.registry import ROLE_IDS, RoleName
from app.features.authorization.service import effective_permissions
from app.features.authorization.tenant import lock_merchant
from app.features.merchants.model import Merchant
from app.features.subscriptions.access import covered, require_coverage
from app.features.users.model import EMPLOYEE_ROLE, OWNER_ROLE, User


@dataclass(frozen=True)
class StaffScope:
    merchant_id: UUID
    user_id: UUID
    branch_id: UUID | None


async def lock_role_session(
    db: AsyncSession,
    claims: TokenClaims,
    role: RoleName,
    *,
    merchant_id: UUID | None = None,
) -> None:
    # Match the user-before-session order used by logout and password reset.
    actor = await db.scalar(
        select(User.id)
        .where(
            User.id == claims.user_id,
            User.is_active.is_(True),
            User.role_id == ROLE_IDS[role],
            User.merchant_id.is_not_distinct_from(merchant_id),
        )
        .with_for_update(read=True)
    )
    if (
        actor is None
        or await db.scalar(
            select(AuthSession.id)
            .where(
                *live_session_conditions(claims),
            )
            .with_for_update(read=True)
        )
        is None
    ):
        raise authentication_failed()


async def lock_owner_merchant(
    db: AsyncSession,
    merchant_id: UUID,
    claims: TokenClaims,
    *,
    exclusive: bool = False,
    operational: bool = True,
) -> Merchant:
    merchant = await lock_merchant(
        db, merchant_id, exclusive=exclusive, active_only=True
    )
    await lock_role_session(
        db, claims, RoleName.MERCHANT_OWNER, merchant_id=merchant_id
    )
    if operational:
        await require_coverage(db, merchant_id)
    return merchant


def staff_scope(actor: UserSession, permission: str) -> StaffScope:
    profile = actor.profile
    if (
        profile.merchant_id is None
        or permission not in registry.PERMISSIONS
        or (
            profile.role != RoleName.MERCHANT_OWNER
            and (
                profile.role != RoleName.EMPLOYEE
                or permission not in profile.permissions
            )
        )
    ):
        raise HTTPException(403, "Insufficient authorization.")
    return StaffScope(profile.merchant_id, profile.id, profile.branch_id)


async def lock_staff_scope(
    db: AsyncSession,
    actor: UserSession,
    permission: str,
    *,
    operational: bool = True,
    check_coverage: bool = True,
) -> StaffScope:
    staff_scope(actor, permission)
    # Staff writes protect the actor and session state without updating either row.
    current = await lock_live_session(db, actor.claims, read=True)
    if current is None:
        raise authentication_failed()
    user, _ = current
    if user.merchant_id is None or user.role_id not in {OWNER_ROLE, EMPLOYEE_ROLE}:
        raise HTTPException(403, "Insufficient authorization.")
    # Permission writers lock the same user row, so a revoked grant cannot pass this check.
    if user.role_id == EMPLOYEE_ROLE and permission not in await effective_permissions(
        db, user.id, RoleName.EMPLOYEE
    ):
        raise HTTPException(403, "Insufficient authorization.")
    if check_coverage and (operational or user.role_id == EMPLOYEE_ROLE):
        await require_coverage(db, user.merchant_id, user.branch_id)
    return StaffScope(user.merchant_id, user.id, user.branch_id)


async def require_locked_operation_access(
    db: AsyncSession, actor: UserSession, scope: StaffScope, branch_id: UUID
) -> None:
    # Staff scope holds shared locks on the live actor and session, but time-based restrictions can expire while waiting.
    session = (
        select(AuthSession.id).where(*live_session_conditions(actor.claims)).exists()
    )
    live, eligible = (
        await db.execute(select(session, covered(scope.merchant_id, branch_id)))
    ).one()
    if not live:
        raise authentication_failed()
    if not eligible:
        await require_coverage(db, scope.merchant_id, branch_id)

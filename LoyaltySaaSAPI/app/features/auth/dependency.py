from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends
from fastapi.security import APIKeyCookie
from sqlalchemy import Select, and_, case, func, or_, select
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import get_db
from app.core.security import TokenClaims, verify_token
from app.features.auth.cookies import ACCESS_COOKIE
from app.features.auth.model import AuthSession
from app.features.auth.sessions import authentication_failed, live_session_conditions
from app.features.authorization.model import Permission, Role
from app.features.authorization.service import permission_codes
from app.features.branches.model import Branch
from app.features.merchants.model import Merchant
from app.features.subscriptions.access import covered, require_coverage
from app.features.users.model import EMPLOYEE_ROLE, USER_PROFILE_COLUMNS, User
from app.features.users.schema import IdentityResponse

_access_cookie = APIKeyCookie(
    name=ACCESS_COOKIE, scheme_name="AccessCookie", auto_error=False
)


def _profile_query() -> Select:
    grants = (
        permission_codes(User.id)
        .with_only_columns(func.array_agg(Permission.code))
        .correlate(User)
        .scalar_subquery()
    )
    return select(
        *USER_PROFILE_COLUMNS,
        Role.name.label("role"),
        case((User.role_id == EMPLOYEE_ROLE, grants)).label("permissions"),
    ).join(Role, Role.id == User.role_id)


@dataclass(frozen=True)
class UserSession:
    claims: TokenClaims
    profile: IdentityResponse


async def load_identity(db: AsyncSession, user_id: UUID) -> IdentityResponse:
    row = (
        (await db.execute(_profile_query().where(User.id == user_id))).mappings().one()
    )
    return _identity(row)


def _identity(row: RowMapping) -> IdentityResponse:
    return IdentityResponse.model_validate(
        {**row, "permissions": sorted(row["permissions"] or ())}
    )


async def get_active_user(
    token: Annotated[str | None, Depends(_access_cookie)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> UserSession:
    claims = verify_token(token, "access") if token else None
    if claims is None:
        raise authentication_failed()

    async with db.begin():
        row = (
            (
                await db.execute(
                    _profile_query()
                    .add_columns(
                        case(
                            (
                                User.role_id == EMPLOYEE_ROLE,
                                covered(User.merchant_id, User.branch_id),
                            ),
                            else_=True,
                        ).label("subscription_access")
                    )
                    .join(AuthSession, AuthSession.user_id == User.id)
                    .outerjoin(Merchant, Merchant.id == User.merchant_id)
                    .outerjoin(
                        Branch,
                        and_(
                            Branch.id == User.branch_id,
                            Branch.merchant_id == User.merchant_id,
                        ),
                    )
                    .where(
                        User.id == claims.user_id,
                        User.is_active.is_(True),
                        *live_session_conditions(claims),
                        or_(User.merchant_id.is_(None), Merchant.is_active.is_(True)),
                        or_(User.branch_id.is_(None), Branch.is_active.is_(True)),
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise authentication_failed()
        if not row["subscription_access"]:
            await require_coverage(db, row["merchant_id"], row["branch_id"])
        return UserSession(claims=claims, profile=_identity(row))


ActiveUser = Annotated[UserSession, Depends(get_active_user)]

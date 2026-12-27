from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import APIError
from app.core.security import TokenClaims, create_token, hash_token
from app.features.auth.model import AuthSession
from app.features.authorization.tenant import lock_active_scope
from app.features.users.model import User


@dataclass(frozen=True)
class SessionTokens:
    access: str
    access_expires_at: datetime
    refresh: str
    refresh_expires_at: datetime


def authentication_failed(
    detail: str = "Invalid or expired authentication.",
    *,
    code: str = "AUTHENTICATION_REQUIRED",
) -> HTTPException:
    return APIError(401, code, detail)


def issue_tokens(session: AuthSession) -> SessionTokens:
    access_expiration = min(
        datetime.now(timezone.utc).replace(microsecond=0)
        + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
        session.expires_at,
    )
    refresh = create_token(
        session.user_id,
        session.id,
        session.expires_at,
        "refresh",
        refresh_generation=session.refresh_generation,
    )
    session.refresh_token_hash = hash_token(refresh)
    return SessionTokens(
        create_token(session.user_id, session.id, access_expiration, "access"),
        access_expiration,
        refresh,
        session.expires_at,
    )


def live_session_conditions(claims: TokenClaims):
    return (
        AuthSession.id == claims.session_id,
        AuthSession.user_id == claims.user_id,
        AuthSession.revoked_at.is_(None),
        AuthSession.expires_at > func.statement_timestamp(),
    )


async def lock_live_session(
    db: AsyncSession, claims: TokenClaims, *, read: bool = False
) -> tuple[User, AuthSession] | None:
    scope = (
        await db.execute(
            select(User.merchant_id, User.branch_id).where(
                User.id == claims.user_id, User.is_active.is_(True)
            )
        )
    ).one_or_none()
    if scope is None or not await lock_active_scope(
        db, scope.merchant_id, scope.branch_id
    ):
        return None
    user = await db.scalar(
        select(User)
        .where(
            User.id == claims.user_id,
            User.is_active.is_(True),
            User.merchant_id.is_not_distinct_from(scope.merchant_id),
            User.branch_id.is_not_distinct_from(scope.branch_id),
        )
        .with_for_update(read=read)
    )
    if user is None:
        return None
    session = await db.scalar(
        select(AuthSession)
        .where(*live_session_conditions(claims))
        .with_for_update(read=read)
    )
    return (user, session) if session is not None else None


async def revoke_user_sessions(db: AsyncSession, user_id: UUID) -> None:
    # Caller holds the user lock, so concurrent logins cannot escape revocation.
    await db.execute(
        update(AuthSession)
        .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=func.statement_timestamp())
    )


async def revoke_scope_sessions(
    db: AsyncSession, merchant_id: UUID, *, branch_id: UUID | None = None
) -> None:
    # Caller holds the exclusive merchant or branch row lock.
    users = select(User.id).where(User.merchant_id == merchant_id)
    if branch_id is not None:
        users = users.where(User.branch_id == branch_id)
    await db.execute(
        update(AuthSession)
        .where(AuthSession.user_id.in_(users), AuthSession.revoked_at.is_(None))
        .values(revoked_at=func.statement_timestamp())
    )

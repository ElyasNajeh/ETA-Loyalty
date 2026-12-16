from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from redis.asyncio import Redis
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_token, hash_password, verify_password, verify_token
from app.features.admins.model import Admin
from app.features.auth.dependency import authentication_failed
from app.features.auth.model import AuthSession
from app.features.auth.rate_limit import login_slot
from app.features.auth.service import revoke_admin_sessions
from app.shared import crud

_VERIFICATION_LIFETIME = timedelta(minutes=5)
_PURPOSE = "password-change"


def _active_session(admin_id: int, session_id: int) -> Select[tuple[datetime]]:
    return select(AuthSession.expires_at).where(
        AuthSession.id == session_id,
        AuthSession.admin_id == admin_id,
        AuthSession.revoked_at.is_(None),
        AuthSession.expires_at > func.statement_timestamp(),
    )


async def verify_current_password(
    db: AsyncSession, redis: Redis, client_ip: str, identity: tuple[int, int], password: str,
) -> str:
    admin_id, session_id = identity
    async with login_slot(redis, client_ip, str(admin_id), password_change=True) as finish:
        async with db.begin():
            password_hash = await db.scalar(
                select(Admin.password_hash).where(Admin.id == admin_id, _active_session(*identity).exists())
            )
        if password_hash is None:
            raise authentication_failed()
        verified = await verify_password(password, password_hash)
        await finish(verified)
        if not verified:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Current password is incorrect.")
        async with db.begin():
            still_active = await db.scalar(
                select(Admin.id).where(
                    Admin.id == admin_id, Admin.password_hash == password_hash, _active_session(*identity).exists(),
                )
            )
            if still_active is None:
                raise authentication_failed()

    return create_token(
        admin_id, session_id, datetime.now(timezone.utc) + _VERIFICATION_LIFETIME, _PURPOSE,
    )


async def change_password(
    db: AsyncSession, identity: tuple[int, int], verification_token: str, new_password: str,
) -> None:
    def require_verification() -> None:
        if verify_token(verification_token, _PURPOSE) != identity:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Password verification is invalid or expired.")

    require_verification()
    async with db.begin():
        # Use the same lock order as an administrative reset and serialize with logout.
        admin = await db.get(Admin, identity[0], with_for_update=True)
        expires_at = await db.scalar(_active_session(*identity).with_for_update())
        if admin is None or expires_at is None:
            raise authentication_failed()
        new_hash = await hash_password(new_password)
        require_verification()
        if expires_at <= datetime.now(timezone.utc):
            raise authentication_failed()
        await crud.update(db, admin, {"password_hash": new_hash}, allowed_fields={"password_hash"})
        # The proof cannot be reused once its bound session has been revoked.
        await revoke_admin_sessions(db, admin.id)

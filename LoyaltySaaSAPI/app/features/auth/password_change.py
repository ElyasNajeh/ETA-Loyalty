import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import HTTPException
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import APIError
from app.core.logging import log_event
from app.core.security import TokenClaims, hash_password, verify_password
from app.features.auth.rate_limit import login_slot
from app.features.auth.schema import ChangePasswordRequest
from app.features.auth.sessions import (
    authentication_failed,
    lock_live_session,
    revoke_user_sessions,
)
from app.features.users.model import User


@asynccontextmanager
async def verified_current_password(
    db: AsyncSession,
    redis: Redis,
    client_ip: str,
    claims: TokenClaims,
    password: str,
) -> AsyncIterator[str]:
    async with login_slot(
        redis, client_ip, str(claims.user_id), password_change=True
    ) as finish:
        async with db.begin():
            old_hash = await db.scalar(
                select(User.password_hash).where(User.id == claims.user_id)
            )
        if old_hash is None:
            raise authentication_failed()
        verified = await verify_password(password, old_hash)
        await finish(verified)
        if not verified:
            raise APIError(
                403, "INCORRECT_CURRENT_PASSWORD", "Current password is incorrect."
            )
        yield old_hash


async def change_password(
    db: AsyncSession,
    redis: Redis,
    client_ip: str,
    claims: TokenClaims,
    data: ChangePasswordRequest,
) -> None:
    async with verified_current_password(
        db, redis, client_ip, claims, data.current_password.get_secret_value()
    ) as old_hash:
        if data.current_password == data.new_password:
            raise HTTPException(
                422, "New password must differ from the current password."
            )
        replacement = await hash_password(data.new_password.get_secret_value())

        async with db.begin():
            locked = await lock_live_session(db, claims)
            if locked is None or locked[0].password_hash != old_hash:
                raise authentication_failed()
            user, _ = locked
            user.password_hash = replacement
            await revoke_user_sessions(db, user.id)
    log_event(logging.INFO, "password_changed_sessions_revoked")

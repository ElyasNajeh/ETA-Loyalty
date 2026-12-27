from datetime import UTC, datetime, timedelta
from hmac import compare_digest
from secrets import randbelow
from uuid import UUID, uuid4

import httpx
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import APIError
from app.core.redis import limit_request
from app.core.security import TokenClaims, scoped_digest
from app.features.auth import brevo
from app.features.auth.model import AuthSession, EmailChangeChallenge
from app.features.auth.schema import (
    EmailChangeSent,
    EmailChangeVerified,
    StartEmailChange,
    VerifyEmailChange,
)
from app.features.auth.sessions import authentication_failed, lock_live_session
from app.features.subscriptions.access import require_coverage
from app.features.users.model import User

CODE_LIFETIME = timedelta(minutes=10)
VERIFIED_LIFETIME = timedelta(minutes=5)
COOLDOWN = timedelta(seconds=60)
_ROLLING_BUDGET = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - 86400000)
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[1]) then
    local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')[2]
    return math.max(1, math.ceil((tonumber(oldest) + 86400000 - now) / 1000))
end
redis.call('ZADD', KEYS[1], now, ARGV[2])
redis.call('PEXPIRE', KEYS[1], 86400000)
return 0
"""


def _wait(code: str, seconds: int) -> APIError:
    error = APIError(429, code, "Please wait before trying again.")
    error.headers = {"Retry-After": str(seconds)}
    return error


def _unavailable() -> APIError:
    return APIError(
        503, "EMAIL_DELIVERY_UNAVAILABLE", "Verification email could not be sent."
    )


def _digest(claims: TokenClaims, challenge: UUID, email: str, code: str) -> str:
    value = f"{claims.user_id}:{claims.session_id}:{challenge}:{code}:{email}".encode()
    return scoped_digest("loyalty/email-change-code/v1", value).hex()


async def _limits(
    redis: Redis,
    purpose: str,
    claims: TokenClaims,
    ip: str,
    email: str,
    limits: tuple[int, int, int, int],
) -> None:
    for axis, value, cap in zip(
        ("user", "session", "ip", "email"),
        (str(claims.user_id), str(claims.session_id), ip, email),
        limits,
        strict=True,
    ):
        await limit_request(redis, f"email-change:{purpose}:{axis}", value, cap, 900)


async def _budget(redis: Redis) -> None:
    try:
        wait = await redis.eval(
            _ROLLING_BUDGET,
            1,
            f"loyaltysaas:{settings.APP_ENV}:brevo:email-budget",
            settings.BREVO_DAILY_LIMIT,
            str(uuid4()),
        )
    except RedisError:
        raise _unavailable() from None
    if wait:
        raise _wait("EMAIL_SEND_LIMIT", wait)


async def lock_profile_account(
    db: AsyncSession, claims: TokenClaims
) -> tuple[User, AuthSession]:
    locked = await lock_live_session(db, claims)
    if locked is None:
        raise authentication_failed()
    user, session = locked
    if user.merchant_id is not None:
        await require_coverage(db, user.merchant_id, user.branch_id)
    return user, session


async def _challenge(db: AsyncSession, user_id: UUID) -> EmailChangeChallenge | None:
    return await db.get(EmailChangeChallenge, user_id, with_for_update=True)


async def _expire(db: AsyncSession) -> None:
    # Send volume is bounded. Clean a small batch without waiting on in-use rows.
    old = (
        select(EmailChangeChallenge.user_id)
        .where(
            EmailChangeChallenge.expires_at < datetime.now(UTC) - COOLDOWN,
        )
        .order_by(EmailChangeChallenge.expires_at)
        .limit(50)
        .with_for_update(skip_locked=True)
    )
    async with db.begin():
        await db.execute(
            delete(EmailChangeChallenge).where(EmailChangeChallenge.user_id.in_(old))
        )


async def start(
    db: AsyncSession,
    redis: Redis,
    client: httpx.AsyncClient,
    claims: TokenClaims,
    ip: str,
    data: StartEmailChange,
) -> EmailChangeSent:
    if not brevo.configured():
        raise _unavailable()
    await _limits(redis, "send", claims, ip, data.email, (12, 8, 40, 5))
    await _expire(db)
    code = f"{randbelow(1_000_000):06d}"
    challenge_id = uuid4()
    blocked_until = None
    async with db.begin():
        user, _ = await lock_profile_account(db, claims)
        if user.email == data.email:
            raise APIError(409, "EMAIL_UNCHANGED", "Enter a different email address.")
        row = await _challenge(db, user.id)
        now = datetime.now(UTC)
        if row and row.created_at + COOLDOWN > now:
            if row.email != data.email and row.session_id == claims.session_id:
                row.invalidated_at = now
            blocked_until = row.created_at + COOLDOWN
        else:
            if row is None:
                row = EmailChangeChallenge(user_id=user.id)
                db.add(row)
            row.session_id = claims.session_id
            row.challenge_id = challenge_id
            row.email = data.email
            row.code_hash = _digest(claims, challenge_id, data.email, code)
            row.attempts = 0
            row.created_at = now
            row.expires_at = now + CODE_LIFETIME
            row.verified_at = row.consumed_at = row.invalidated_at = None
    if blocked_until:
        seconds = max(1, -int((now - blocked_until) // timedelta(seconds=1)))
        raise _wait("EMAIL_RESEND_WAIT", seconds)

    try:
        await _budget(redis)
    except APIError:
        await cancel(db, claims, challenge_id)
        raise
    delivery = await brevo.send_code(client, data.email, code, data.language)
    if delivery == "rejected":
        await cancel(db, claims, challenge_id)
        raise _unavailable()
    return EmailChangeSent(
        challenge_id=challenge_id,
        expires_at=now + CODE_LIFETIME,
        resend_at=now + COOLDOWN,
        delivery=delivery,
    )


def _matches(
    row: EmailChangeChallenge | None,
    claims: TokenClaims,
    challenge_id: UUID | None,
    email: str,
    now: datetime,
) -> bool:
    return bool(
        row
        and row.challenge_id == challenge_id
        and row.session_id == claims.session_id
        and row.email == email
        and row.expires_at > now
        and row.consumed_at is None
        and row.invalidated_at is None
    )


async def cancel(db: AsyncSession, claims: TokenClaims, challenge_id: UUID) -> None:
    async with db.begin():
        await lock_profile_account(db, claims)
        row = await _challenge(db, claims.user_id)
        if (
            row
            and row.challenge_id == challenge_id
            and row.session_id == claims.session_id
            and row.consumed_at is None
        ):
            row.invalidated_at = datetime.now(UTC)


def _verification_error() -> APIError:
    return APIError(
        422, "EMAIL_VERIFICATION_REQUIRED", "Verify the new email address to continue."
    )


async def verify(
    db: AsyncSession,
    redis: Redis,
    claims: TokenClaims,
    ip: str,
    data: VerifyEmailChange,
) -> EmailChangeVerified:
    await _limits(redis, "verify", claims, ip, data.email, (30, 20, 90, 20))
    async with db.begin():
        await lock_profile_account(db, claims)
        row = await _challenge(db, claims.user_id)
        now = datetime.now(UTC)
        if (
            row is None
            or not _matches(row, claims, data.challenge_id, data.email, now)
            or row.verified_at is not None
            or row.attempts >= 5
        ):
            raise _verification_error()
        row.attempts += 1
        correct = compare_digest(
            row.code_hash, _digest(claims, data.challenge_id, data.email, data.code)
        )
        if correct:
            row.verified_at = now
            until = min(row.expires_at, now + VERIFIED_LIFETIME)
        elif row.attempts >= 5:
            row.invalidated_at = now
        locked = row.attempts >= 5
    if not correct:
        if locked:
            raise APIError(
                422,
                "EMAIL_CODE_LOCKED",
                "Too many incorrect codes. Request a new code.",
            )
        raise APIError(422, "EMAIL_CODE_INVALID", "The code is incorrect.")
    return EmailChangeVerified(expires_at=until)


async def consume(
    db: AsyncSession, claims: TokenClaims, challenge_id: UUID | None, email: str
) -> None:
    """Called under the live user and session locks in the profile transaction."""
    row = await _challenge(db, claims.user_id)
    now = datetime.now(UTC)
    if (
        row is None
        or not _matches(row, claims, challenge_id, email, now)
        or row.verified_at is None
        or row.verified_at + VERIFIED_LIFETIME <= now
    ):
        raise _verification_error()
    row.consumed_at = now

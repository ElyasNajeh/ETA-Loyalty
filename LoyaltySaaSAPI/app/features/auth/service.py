import logging
from datetime import datetime, timedelta, timezone
from hmac import compare_digest
from ipaddress import ip_address
from unicodedata import normalize
from uuid import uuid4

from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import log_event
from app.core.security import (
    TokenClaims,
    hash_password,
    hash_token,
    password_needs_rehash,
    verify_password,
    verify_token,
)
from app.features.auth.dependency import load_identity
from app.features.auth.model import AuthSession
from app.features.auth.rate_limit import login_slot
from app.features.auth.schema import LoginRequest
from app.features.auth.sessions import (
    SessionTokens,
    authentication_failed,
    issue_tokens,
    lock_live_session,
    revoke_user_sessions,
)
from app.features.authorization.tenant import lock_active_scope
from app.features.subscriptions.access import require_coverage
from app.features.users.model import CASE_COLLATION, EMPLOYEE_ROLE, User
from app.features.users.schema import IdentityResponse, normalize_username

# A synthetic Argon2id hash with the normal work factor and no corresponding account.
_DUMMY_PASSWORD_HASH = (
    "$argon2id$v=19$m=65536,t=3,p=2$AAAAAAAAAAAAAAAAAAAAAA$"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
)


def _client_address(value: str) -> str | None:
    try:
        return str(ip_address(value.split("%", 1)[0]))
    except ValueError:
        return None


async def login(
    db: AsyncSession,
    redis: Redis,
    client_ip: str,
    user_agent: str | None,
    data: LoginRequest,
) -> tuple[SessionTokens, IdentityResponse]:
    account_key = normalize("NFC", normalize("NFC", data.username.strip()).casefold())
    try:
        username = normalize_username(data.username)
    except ValueError:
        username = None

    async with login_slot(
        redis, _client_address(client_ip) or "unknown", account_key
    ) as finish:
        username_matches = func.lower(User.username.collate(CASE_COLLATION)) == username
        async with db.begin():
            candidate = (
                None
                if username is None
                else (
                    await db.execute(
                        select(
                            User.id,
                            User.password_hash,
                            User.is_active,
                            User.merchant_id,
                            User.branch_id,
                        ).where(username_matches)
                    )
                ).one_or_none()
            )

        current_hash = candidate.password_hash if candidate else ""
        supported = current_hash.startswith("$argon2id$")
        password = data.password.get_secret_value()
        verified = await verify_password(
            password, current_hash if supported else _DUMMY_PASSWORD_HASH
        )
        if (
            candidate is None
            or not supported
            or not verified
            or not candidate.is_active
        ):
            await finish(False)
            raise authentication_failed(
                "Invalid username or password.", code="INVALID_CREDENTIALS"
            )

        replacement = (
            await hash_password(password)
            if password_needs_rehash(current_hash)
            else None
        )
        async with db.begin():
            if not await lock_active_scope(
                db, candidate.merchant_id, candidate.branch_id
            ):
                await finish(False)
                raise authentication_failed(
                    "Invalid username or password.", code="INVALID_CREDENTIALS"
                )
            user = await db.scalar(
                select(User)
                .where(
                    User.id == candidate.id,
                    User.password_hash == current_hash,
                    User.is_active.is_(True),
                    username_matches,
                    User.merchant_id.is_not_distinct_from(candidate.merchant_id),
                    User.branch_id.is_not_distinct_from(candidate.branch_id),
                )
                .with_for_update()
            )
            if user is None:
                await finish(False)
                raise authentication_failed(
                    "Invalid username or password.", code="INVALID_CREDENTIALS"
                )
            if user.role_id == EMPLOYEE_ROLE:
                await require_coverage(db, user.merchant_id, user.branch_id)
            if replacement is not None:
                user.password_hash = replacement

            now = datetime.now(timezone.utc).replace(microsecond=0)
            session = AuthSession(
                id=uuid4(),
                user_id=user.id,
                refresh_generation=0,
                expires_at=now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
                last_used_at=now,
                ip_address=_client_address(client_ip),
                user_agent="".join(ch for ch in user_agent[:512] if ch.isprintable())
                if user_agent
                else None,
            )
            tokens = issue_tokens(session)
            db.add(session)
            await db.flush()
            profile = await load_identity(db, user.id)
            await finish(True)
    log_event(logging.INFO, "login_succeeded")
    return tokens, profile


async def refresh(
    db: AsyncSession, token: str | None
) -> tuple[SessionTokens, IdentityResponse]:
    claims = verify_token(token, "refresh") if token else None
    if claims is None or claims.refresh_generation is None or token is None:
        raise authentication_failed()

    async with db.begin():
        locked = await lock_live_session(db, claims)
        if locked is None:
            raise authentication_failed()
        user, session = locked
        reused = claims.refresh_generation < session.refresh_generation
        if reused:
            # A signed earlier generation belongs to this exact session. Commit revocation
            # before returning the error so it cannot roll back with the rejected refresh.
            session.revoked_at = func.statement_timestamp()
        elif (
            claims.refresh_generation != session.refresh_generation
            or not compare_digest(session.refresh_token_hash, hash_token(token))
        ):
            raise authentication_failed()
        else:
            if user.role_id == EMPLOYEE_ROLE:
                await require_coverage(db, user.merchant_id, user.branch_id)
            session.refresh_generation += 1
            session.last_used_at = func.statement_timestamp()
            tokens = issue_tokens(session)
            profile = await load_identity(db, user.id)
    if reused:
        log_event(logging.WARNING, "refresh_replay_session_revoked")
        raise authentication_failed()
    return tokens, profile


async def logout(
    db: AsyncSession, access: str | None, refresh_token: str | None
) -> None:
    access_claims = verify_token(access, "access") if access else None
    refresh_claims = verify_token(refresh_token, "refresh") if refresh_token else None
    claims = access_claims or refresh_claims
    if claims is None:
        return
    async with db.begin():
        locked = await lock_live_session(db, claims)
        if locked is None:
            return
        _, session = locked
        if access_claims is None and (
            refresh_token is None
            or claims.refresh_generation is None
            or claims.refresh_generation > session.refresh_generation
            or (
                claims.refresh_generation == session.refresh_generation
                and not compare_digest(
                    session.refresh_token_hash, hash_token(refresh_token)
                )
            )
        ):
            return
        session.revoked_at = func.statement_timestamp()
    log_event(logging.INFO, "session_logged_out")


async def logout_all(db: AsyncSession, claims: TokenClaims) -> None:
    async with db.begin():
        if await lock_live_session(db, claims) is None:
            raise authentication_failed()
        await revoke_user_sessions(db, claims.user_id)
    log_event(logging.INFO, "all_sessions_logged_out")

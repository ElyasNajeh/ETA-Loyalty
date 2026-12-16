from datetime import datetime, timedelta, timezone

from redis.asyncio import Redis
from sqlalchemy import ColumnElement, Text, cast, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_token, hash_token, verify_password, verify_token
from app.features.admins.model import CASE_COLLATION, Admin
from app.features.admins.schema import AdminResponse
from app.features.auth.dependency import ADMIN_PROFILE_COLUMNS, authentication_failed
from app.features.auth.model import AuthSession
from app.features.auth.rate_limit import login_slot
from app.features.auth.schema import LoginRequest
from app.shared import crud

# A bcrypt hash with the normal work factor and no corresponding account.
_DUMMY_PASSWORD_HASH = "$2b$12$iFky8cvFP20rc.ZJ90q.POk6hKKdt2asI9CnCbFPdbmpzlgqa5yLe"


def _issue_tokens(admin_id: int, session_id: int, expires_at: datetime) -> tuple[str, str]:
    access_expiration = min(
        datetime.now(timezone.utc) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
        expires_at,
    )
    return (
        create_token(admin_id, session_id, access_expiration, "access"),
        create_token(admin_id, session_id, expires_at, "refresh"),
    )


async def start_session(db: AsyncSession, admin_id: int) -> tuple[str, str, datetime]:
    expires_at = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(
        days=settings.REFRESH_TOKEN_EXPIRE_DAYS
    )
    # Reserve the generated ID so the initial insert can store the actual refresh hash.
    session_id = await db.scalar(
        text("SELECT nextval(pg_get_serial_sequence('auth_sessions', 'id')::regclass)")
    )
    access_token, refresh_token = _issue_tokens(admin_id, session_id, expires_at)
    await crud.create(
        db,
        AuthSession(
            id=session_id,
            admin_id=admin_id,
            token_hash=hash_token(refresh_token),
            expires_at=expires_at,
        ),
    )
    return access_token, refresh_token, expires_at


async def login(
    db: AsyncSession, redis: Redis, client_ip: str, data: LoginRequest
) -> tuple[str, str, datetime]:
    username = data.username.lower()
    username_matches = func.lower(cast(Admin.username, Text).collate(CASE_COLLATION)) == username
    async with login_slot(redis, client_ip, username) as finish:
        async with db.begin():
            candidate = (
                await db.execute(
                    select(Admin.id, Admin.password_hash).where(username_matches)
                )
            ).one_or_none()
        verified = await verify_password(
            data.password.get_secret_value(),
            candidate.password_hash if candidate else _DUMMY_PASSWORD_HASH,
        )
        if candidate is None or not verified:
            await finish(False)
            raise authentication_failed("Invalid username or password.")

        async with db.begin():
            # Serialize session creation with password updates and recheck the verified hash.
            admin_id = await db.scalar(
                select(Admin.id).where(
                    Admin.id == candidate.id,
                    Admin.password_hash == candidate.password_hash,
                    username_matches,
                ).with_for_update()
            )
            if admin_id is None:
                await finish(False)
                raise authentication_failed("Invalid username or password.")

            tokens = await start_session(db, admin_id)
            await finish(True)
        return tokens


def _refresh_conditions(
    admin_id: int, session_id: int, token: str
) -> tuple[ColumnElement[bool], ...]:
    return (
        AuthSession.id == session_id,
        AuthSession.admin_id == admin_id,
        AuthSession.token_hash == hash_token(token),
        AuthSession.revoked_at.is_(None),
        AuthSession.expires_at > func.statement_timestamp(),
    )


async def refresh(db: AsyncSession, token: str | None) -> tuple[tuple[str, str, datetime], AdminResponse]:
    identity = verify_token(token, "refresh") if token else None
    if identity is None:
        raise authentication_failed()

    async with db.begin():
        row = (await db.execute(
            select(AuthSession, *ADMIN_PROFILE_COLUMNS)
            .join(Admin, Admin.id == AuthSession.admin_id)
            .where(*_refresh_conditions(*identity, token))
            .with_for_update(of=AuthSession)
        )).one_or_none()
        if row is None:
            raise authentication_failed()
        session = row[0]
        if session.expires_at <= datetime.now(timezone.utc):
            raise authentication_failed()
        access_token, refresh_token = _issue_tokens(session.admin_id, session.id, session.expires_at)
        session.token_hash = hash_token(refresh_token)
        expires_at = session.expires_at
        profile = AdminResponse.model_validate(row._mapping)
    return (access_token, refresh_token, expires_at), profile


async def logout(db: AsyncSession, token: str | None) -> None:
    identity = verify_token(token, "refresh") if token else None
    if identity is None:
        return
    async with db.begin():
        await db.execute(
            update(AuthSession)
            .where(*_refresh_conditions(*identity, token))
            .values(revoked_at=func.statement_timestamp())
        )


async def revoke_admin_sessions(db: AsyncSession, admin_id: int) -> None:
    await db.execute(
        update(AuthSession)
        .where(AuthSession.admin_id == admin_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=func.statement_timestamp())
    )

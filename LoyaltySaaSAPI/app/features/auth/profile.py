from redis.asyncio import Redis
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import APIError
from app.core.security import TokenClaims
from app.features.audit.service import record
from app.features.auth.dependency import load_identity
from app.features.auth.email_change import consume, lock_profile_account
from app.features.auth.password_change import verified_current_password
from app.features.auth.schema import UpdateOwnProfile
from app.features.auth.sessions import authentication_failed
from app.features.users.model import EMPLOYEE_ROLE
from app.features.users.schema import IdentityResponse
from app.features.users.service import duplicate_user_error


async def update_own_profile(
    db: AsyncSession,
    redis: Redis,
    client_ip: str,
    claims: TokenClaims,
    data: UpdateOwnProfile,
) -> IdentityResponse:
    try:
        async with (
            verified_current_password(
                db, redis, client_ip, claims, data.current_password.get_secret_value()
            ) as password_hash,
            db.begin(),
        ):
            user, _ = await lock_profile_account(db, claims)
            if user.password_hash != password_hash:
                raise authentication_failed()
            if user.role_id == EMPLOYEE_ROLE and user.username != data.username:
                raise APIError(
                    403,
                    "EMPLOYEE_USERNAME_READ_ONLY",
                    "The employee username can only be changed by an administrator.",
                )
            if user.email != data.email or data.email_verification_id is not None:
                await consume(db, claims, data.email_verification_id, data.email)
            changes = []
            for field in ("full_name", "username", "email"):
                value = getattr(data, field)
                if getattr(user, field) != value:
                    setattr(user, field, value)
                    changes.append(field)
            if changes:
                record(
                    db,
                    actor_user_id=user.id,
                    merchant_id=user.merchant_id,
                    branch_id=user.branch_id,
                    action="account.profile_updated",
                    entity_type="user",
                    entity_id=user.id,
                    details={"fields": changes},
                )
                await db.flush()
            identity = await load_identity(db, user.id)
    except IntegrityError as exc:
        if error := duplicate_user_error(exc):
            raise error from exc
        raise
    return identity

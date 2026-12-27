from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import APIKeyCookie
from redis.asyncio import Redis

from app.db.database import DB
from app.core.redis import get_redis
from app.core.providers import ProviderHTTP
from app.features.auth import email_change, password_change, profile, service
from app.features.auth.cookies import (
    ACCESS_COOKIE,
    REFRESH_COOKIE,
    clear_session_cookies,
    require_trusted_origin,
    set_session_cookie,
)
from app.features.auth.dependency import ActiveUser
from app.features.auth.schema import (
    ChangePasswordRequest,
    EmailChangeReference,
    EmailChangeSent,
    EmailChangeVerified,
    LoginRequest,
    StartEmailChange,
    UpdateOwnProfile,
    VerifyEmailChange,
)
from app.features.auth.sessions import SessionTokens
from app.features.users.schema import IdentityResponse

router = APIRouter(prefix="/auth", tags=["Authentication"])
AuthRedis = Annotated[Redis, Depends(get_redis)]
RefreshCookie = Annotated[
    str | None,
    Depends(
        APIKeyCookie(name=REFRESH_COOKIE, scheme_name="RefreshCookie", auto_error=False)
    ),
]
AUTH_REQUIRED = {401: {"description": "Invalid, expired or missing authentication"}}
ORIGIN_REQUIRED = {403: {"description": "Untrusted origin or forbidden operation"}}


def _set_tokens(response: Response, tokens: SessionTokens) -> None:
    set_session_cookie(response, ACCESS_COOKIE, tokens.access, tokens.access_expires_at)
    set_session_cookie(
        response, REFRESH_COOKIE, tokens.refresh, tokens.refresh_expires_at
    )


@router.post(
    "/login",
    dependencies=[Depends(require_trusted_origin)],
    responses={
        **AUTH_REQUIRED,
        **ORIGIN_REQUIRED,
        429: {"description": "Rate limit exceeded"},
        503: {"description": "Authentication temporarily unavailable"},
    },
)
async def login(
    data: LoginRequest,
    request: Request,
    response: Response,
    db: DB,
    redis: AuthRedis,
) -> IdentityResponse:
    """Create a device session and deliver the JWTs in HttpOnly cookies."""
    client_ip = request.client.host if request.client else "unknown"
    tokens, identity = await service.login(
        db, redis, client_ip, request.headers.get("user-agent"), data
    )
    _set_tokens(response, tokens)
    return identity


@router.post(
    "/refresh",
    dependencies=[Depends(require_trusted_origin)],
    responses={**AUTH_REQUIRED, **ORIGIN_REQUIRED},
)
async def refresh(response: Response, db: DB, token: RefreshCookie) -> IdentityResponse:
    """Rotate the refresh cookie without extending the device session."""
    tokens, identity = await service.refresh(db, token)
    _set_tokens(response, tokens)
    return identity


@router.post(
    "/logout",
    status_code=204,
    dependencies=[Depends(require_trusted_origin)],
    responses=ORIGIN_REQUIRED,
    openapi_extra={"security": [{"AccessCookie": []}, {"RefreshCookie": []}, {}]},
)
async def logout(request: Request, db: DB) -> Response:
    await service.logout(
        db, request.cookies.get(ACCESS_COOKIE), request.cookies.get(REFRESH_COOKIE)
    )
    return clear_session_cookies()


@router.post(
    "/logout-all", status_code=204, responses={**AUTH_REQUIRED, **ORIGIN_REQUIRED}
)
async def logout_all(request: Request, db: DB, user: ActiveUser) -> Response:
    require_trusted_origin(request)
    await service.logout_all(db, user.claims)
    return clear_session_cookies()


@router.put(
    "/password",
    status_code=204,
    responses={
        **AUTH_REQUIRED,
        **ORIGIN_REQUIRED,
        429: {"description": "Rate limit exceeded"},
        503: {"description": "Authentication temporarily unavailable"},
    },
)
async def change_password(
    data: ChangePasswordRequest,
    request: Request,
    db: DB,
    user: ActiveUser,
    redis: AuthRedis,
) -> Response:
    require_trusted_origin(request)
    client_ip = request.client.host if request.client else "unknown"
    await password_change.change_password(db, redis, client_ip, user.claims, data)
    return clear_session_cookies()


@router.get("/me", responses=AUTH_REQUIRED)
async def me(user: ActiveUser) -> IdentityResponse:
    return user.profile


@router.patch(
    "/me",
    dependencies=[Depends(require_trusted_origin)],
    responses={
        **AUTH_REQUIRED,
        **ORIGIN_REQUIRED,
        409: {"description": "Duplicate username or email"},
        429: {"description": "Rate limit exceeded"},
        503: {"description": "Verification temporarily unavailable"},
    },
)
async def update_me(
    data: UpdateOwnProfile, request: Request, db: DB, user: ActiveUser, redis: AuthRedis
) -> IdentityResponse:
    """Update the signed-in user's personal information after current-password verification."""
    client_ip = request.client.host if request.client else "unknown"
    return await profile.update_own_profile(db, redis, client_ip, user.claims, data)


@router.post(
    "/me/email-verification",
    status_code=202,
    dependencies=[Depends(require_trusted_origin)],
    responses={
        429: {"description": "Resend or sending limit"},
        503: {"description": "Delivery unavailable"},
    },
)
async def send_email_code(
    data: StartEmailChange,
    request: Request,
    db: DB,
    user: ActiveUser,
    redis: AuthRedis,
    client: ProviderHTTP,
) -> EmailChangeSent:
    """Request a code for the new email address of the signed-in account."""
    ip = request.client.host if request.client else "unknown"
    return await email_change.start(db, redis, client, user.claims, ip, data)


@router.post(
    "/me/email-verification/verify",
    dependencies=[Depends(require_trusted_origin)],
    responses={429: {"description": "Verification limit"}},
)
async def verify_email_code(
    data: VerifyEmailChange,
    request: Request,
    db: DB,
    user: ActiveUser,
    redis: AuthRedis,
) -> EmailChangeVerified:
    """Verify the code without modifying account information."""
    ip = request.client.host if request.client else "unknown"
    return await email_change.verify(db, redis, user.claims, ip, data)


@router.delete(
    "/me/email-verification",
    status_code=204,
    dependencies=[Depends(require_trusted_origin)],
)
async def cancel_email_code(
    data: EmailChangeReference, db: DB, user: ActiveUser
) -> Response:
    """Invalidate the referenced verification in the current session."""
    await email_change.cancel(db, user.claims, data.challenge_id)
    return Response(status_code=204)

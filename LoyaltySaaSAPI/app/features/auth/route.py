from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.db import get_db
from app.features.admins.schema import AdminResponse
from app.features.auth import password_change, service
from app.features.auth.dependency import CurrentAdmin, CurrentSession
from app.features.auth.rate_limit import get_login_redis
from app.features.auth.schema import (
    AccessTokenResponse, ChangePasswordRequest, LoginRequest, PasswordVerification, RefreshResponse,
    VerifyPasswordRequest,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])
DB = Annotated[AsyncSession, Depends(get_db)]
_COOKIE_NAME = "refresh_token"
_COOKIE_PATH = "/auth"


def _trusted_origin(request: Request) -> None:
    origins = request.headers.getlist("origin")
    if len(origins) != 1 or origins[0] not in settings.cors_origins:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Untrusted request origin.")


def _set_refresh_cookie(response: Response, refresh_token: str, expires_at: datetime) -> None:
    response.set_cookie(
        _COOKIE_NAME,
        refresh_token,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
        path=_COOKIE_PATH,
        expires=expires_at,
        max_age=max(0, int((expires_at - datetime.now(timezone.utc)).total_seconds())),
    )


@router.post(
    "/login", response_model=AccessTokenResponse, summary="Log in",
    responses={
        401: {"description": "Invalid username or password"},
        403: {"description": "Untrusted request origin"},
        429: {"description": "Login rate limit exceeded"},
        503: {"description": "Login service unavailable"},
    },
)
async def login(
    data: LoginRequest,
    request: Request,
    response: Response,
    db: DB,
    redis: Annotated[Redis, Depends(get_login_redis)],
) -> AccessTokenResponse:
    # Browser logins also create a cookie. CLI calls can omit Origin.
    if "origin" in request.headers:
        _trusted_origin(request)
    client_ip = request.client.host if request.client else "unknown"
    access, refresh_token, expires_at = await service.login(db, redis, client_ip, data)
    _set_refresh_cookie(response, refresh_token, expires_at)
    return AccessTokenResponse(access_token=access)


@router.post(
    "/refresh", response_model=RefreshResponse, summary="Rotate a refresh token and return the current administrator",
    dependencies=[Depends(_trusted_origin)],
    responses={
        401: {"description": "Invalid refresh token"},
        403: {"description": "Untrusted request origin"},
    },
)
async def refresh(request: Request, response: Response, db: DB) -> RefreshResponse:
    (access, refresh_token, expires_at), profile = await service.refresh(db, request.cookies.get(_COOKIE_NAME))
    _set_refresh_cookie(response, refresh_token, expires_at)
    return RefreshResponse(access_token=access, admin=profile)


@router.post(
    "/logout", status_code=status.HTTP_204_NO_CONTENT, response_model=None,
    summary="Revoke the current session", dependencies=[Depends(_trusted_origin)],
    responses={403: {"description": "Untrusted request origin"}},
)
async def logout(request: Request, db: DB) -> Response:
    await service.logout(db, request.cookies.get(_COOKIE_NAME))
    return _clear_session_cookie()


def _clear_session_cookie() -> Response:
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(
        _COOKIE_NAME,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
        path=_COOKIE_PATH,
    )
    return response


@router.post(
    "/password/verify", response_model=PasswordVerification, summary="Verify the current password",
    responses={
        401: {"description": "Authentication required"}, 403: {"description": "Incorrect current password"},
        429: {"description": "Verification rate limit exceeded"}, 503: {"description": "Verification unavailable"},
    },
)
async def verify_password(
    data: VerifyPasswordRequest, request: Request, db: DB,
    session: CurrentSession, redis: Annotated[Redis, Depends(get_login_redis)],
) -> PasswordVerification:
    admin, session_id = session
    client_ip = request.client.host if request.client else "unknown"
    token = await password_change.verify_current_password(
        db, redis, client_ip, (admin.id, session_id), data.current_password.get_secret_value(),
    )
    return PasswordVerification(verification_token=token)


@router.put(
    "/password", status_code=status.HTTP_204_NO_CONTENT, response_model=None, summary="Change the personal password",
    responses={
        401: {"description": "Authentication required"},
        403: {"description": "Password verification is invalid or expired"},
    },
)
async def change_password(data: ChangePasswordRequest, db: DB, session: CurrentSession) -> Response:
    admin, session_id = session
    await password_change.change_password(
        db, (admin.id, session_id), data.verification_token.get_secret_value(), data.new_password.get_secret_value(),
    )
    return _clear_session_cookie()


@router.get(
    "/me", response_model=AdminResponse, summary="Get the authenticated admin",
    responses={401: {"description": "Authentication required"}},
)
async def me(current_admin: CurrentAdmin) -> AdminResponse:
    return current_admin

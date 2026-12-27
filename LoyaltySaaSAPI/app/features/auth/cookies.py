from datetime import datetime, timezone

from fastapi import HTTPException, Request, Response

from app.core.config import API_V1_PREFIX, settings

ACCESS_COOKIE = "access_token"
REFRESH_COOKIE = "refresh_token"
COOKIE_PATHS = {ACCESS_COOKIE: API_V1_PREFIX, REFRESH_COOKIE: f"{API_V1_PREFIX}/auth"}


def require_trusted_origin(request: Request) -> None:
    origins = request.headers.getlist("origin")
    if len(origins) != 1 or origins[0] not in settings.cors_origins:
        raise HTTPException(403, "Untrusted request origin.")


def set_session_cookie(
    response: Response, name: str, token: str, expires_at: datetime
) -> None:
    response.set_cookie(
        name,
        token,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
        path=COOKIE_PATHS[name],
        expires=expires_at,
        max_age=max(0, int((expires_at - datetime.now(timezone.utc)).total_seconds())),
    )


def clear_session_cookies() -> Response:
    response = Response(status_code=204)
    for name, path in COOKIE_PATHS.items():
        response.delete_cookie(
            name,
            path=path,
            httponly=True,
            secure=settings.COOKIE_SECURE,
            samesite=settings.COOKIE_SAMESITE,
        )
    return response

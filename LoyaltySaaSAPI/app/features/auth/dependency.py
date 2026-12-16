from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import verify_token
from app.db.db import get_db
from app.features.admins.model import Admin
from app.features.admins.schema import AdminResponse
from app.features.auth.model import AuthSession

_bearer = HTTPBearer(auto_error=False)
ADMIN_PROFILE_COLUMNS = (Admin.id, Admin.username, Admin.email, Admin.created_at, Admin.updated_at)


def authentication_failed(detail: str = "Invalid or expired authentication.") -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED, detail, headers={"WWW-Authenticate": "Bearer"}
    )


async def get_current_session(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> tuple[AdminResponse, int]:
    identity = verify_token(credentials.credentials, "access") if credentials else None
    if identity is None:
        raise authentication_failed()

    admin_id, session_id = identity
    try:
        admin = (await db.execute(
            select(*ADMIN_PROFILE_COLUMNS)
            .join(AuthSession, AuthSession.admin_id == Admin.id)
            .where(
                Admin.id == admin_id,
                AuthSession.id == session_id,
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > func.statement_timestamp(),
            )
        )).mappings().one_or_none()
        if admin is None:
            raise authentication_failed()
        return AdminResponse.model_validate(admin), session_id
    finally:
        # Release the auth read transaction before the route reuses this session.
        await db.rollback()


CurrentSession = Annotated[tuple[AdminResponse, int], Depends(get_current_session)]


async def get_current_admin(session: CurrentSession) -> AdminResponse:
    return session[0]


CurrentAdmin = Annotated[AdminResponse, Depends(get_current_admin)]

from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.features.authorization import registry
from app.features.authorization.model import Permission, UserPermission


def permission_codes(user_id: UUID | InstrumentedAttribute[UUID]) -> Select[tuple[str]]:
    return (
        select(Permission.code)
        .join(UserPermission, UserPermission.permission_id == Permission.id)
        .where(
            UserPermission.user_id == user_id,
            Permission.code.in_(tuple(registry.PERMISSIONS)),
        )
    )


async def effective_permissions(
    db: AsyncSession, user_id: UUID, role: registry.RoleName
) -> list[str]:
    if role != registry.RoleName.EMPLOYEE:
        return []
    return list(await db.scalars(permission_codes(user_id).order_by(Permission.code)))

from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException

from app.features.auth.dependency import ActiveUser, UserSession
from app.features.authorization import registry
from app.features.authorization.registry import RoleName


def require_roles(*roles: RoleName) -> Callable[[UserSession], UserSession]:
    def authorize(user: ActiveUser) -> UserSession:
        if user.profile.role not in roles:
            raise HTTPException(403, "Insufficient authorization.")
        return user

    return authorize


def require_permissions(*codes: str) -> Callable[[UserSession], UserSession]:
    def authorize(user: ActiveUser) -> UserSession:
        if not codes or not all(
            code in registry.PERMISSIONS and code in user.profile.permissions
            for code in codes
        ):
            raise HTTPException(403, "Insufficient authorization.")
        return user

    return authorize


require_merchant_owner = require_roles(RoleName.MERCHANT_OWNER)
require_platform_admin = require_roles(RoleName.SUPER_ADMIN)
MerchantOwner = Annotated[UserSession, Depends(require_merchant_owner)]
PlatformAdmin = Annotated[UserSession, Depends(require_platform_admin)]


def merchant_scope(user: UserSession) -> UUID:
    if user.profile.merchant_id is None:
        raise HTTPException(403, "Merchant ownership required.")
    return user.profile.merchant_id

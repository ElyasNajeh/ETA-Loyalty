from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from app.db.database import DB
from app.features.auth.cookies import require_trusted_origin
from app.features.authorization.dependency import PlatformAdmin, require_platform_admin
from app.features.users import service
from app.features.users.schema import (
    PasswordReplacement,
    UserFilters,
    UserProfilePatch,
    UserResponse,
    UserStatus,
)
from app.shared.pagination import PaginatedResponse

router = APIRouter(
    prefix="/merchant-owners",
    tags=["Merchant Owners"],
    dependencies=[Depends(require_platform_admin)],
    responses={
        401: {"description": "Authentication required"},
        403: {"description": "Forbidden"},
    },
)
ORIGIN = [Depends(require_trusted_origin)]
NOT_FOUND = {404: {"description": "Merchant Owner not found"}}
CONFLICT = {409: {"description": "Duplicate username or email"}}


@router.get("")
async def list_merchant_owners(
    filters: Annotated[UserFilters, Query()], db: DB
) -> PaginatedResponse[UserResponse]:
    return await service.list_merchant_owners(db, filters)


@router.get("/{user_id}", responses=NOT_FOUND)
async def get_merchant_owner(user_id: UUID, db: DB) -> UserResponse:
    return await service.get_merchant_owner(db, user_id)


@router.patch("/{user_id}", dependencies=ORIGIN, responses={**NOT_FOUND, **CONFLICT})
async def update_merchant_owner(
    user_id: UUID, data: UserProfilePatch, admin: PlatformAdmin, db: DB
) -> UserResponse:
    return await service.update_merchant_owner(db, admin.claims, user_id, data)


@router.put("/{user_id}/status", dependencies=ORIGIN, responses=NOT_FOUND)
async def set_merchant_owner_status(
    user_id: UUID, data: UserStatus, admin: PlatformAdmin, db: DB
) -> UserResponse:
    return await service.set_merchant_owner_status(
        db, admin.claims, user_id, data.is_active
    )


@router.put(
    "/{user_id}/password", status_code=204, dependencies=ORIGIN, responses=NOT_FOUND
)
async def reset_merchant_owner_password(
    user_id: UUID, data: PasswordReplacement, admin: PlatformAdmin, db: DB
) -> Response:
    await service.reset_merchant_owner_password(
        db, admin.claims, user_id, data.new_password.get_secret_value()
    )
    return Response(status_code=204)

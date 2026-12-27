from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from app.db.database import DB
from app.features.auth.cookies import require_trusted_origin
from app.features.auth.dependency import ActiveUser
from app.features.authorization.dependency import (
    MerchantOwner,
    PlatformAdmin,
    merchant_scope,
    require_merchant_owner,
    require_permissions,
    require_platform_admin,
)
from app.features.authorization.registry import BRANCH_READ, RoleName
from app.features.branches import service
from app.features.branches.schema import (
    BranchCreate,
    BranchFilters,
    BranchResponse,
    BranchUpdate,
)
from app.features.merchants.service import get_merchant
from app.features.users.schema import UserStatus
from app.shared.pagination import PaginatedResponse

WRITE = [Depends(require_trusted_origin)]
platform_router = APIRouter(
    prefix="/merchants/{merchant_id}/branches",
    tags=["Platform Branches"],
    dependencies=[Depends(require_platform_admin)],
)
tenant_router = APIRouter(prefix="/my/branches", tags=["Branches"])
_can_read_branch = require_permissions(BRANCH_READ)


@platform_router.get("")
async def list_branches(
    merchant_id: UUID,
    filters: Annotated[BranchFilters, Query()],
    db: DB,
) -> PaginatedResponse[BranchResponse]:
    await get_merchant(db, merchant_id)
    return await service.list_branches(db, merchant_id, filters)


@platform_router.post("", status_code=201, dependencies=WRITE)
async def create_branch(
    merchant_id: UUID,
    data: BranchCreate,
    admin: PlatformAdmin,
    db: DB,
    cover_trial: bool = False,
) -> BranchResponse:
    return await service.create_branch(
        db, admin.claims, merchant_id, data, cover_trial=cover_trial
    )


@platform_router.get("/{branch_id}")
async def get_branch(merchant_id: UUID, branch_id: UUID, db: DB) -> BranchResponse:
    return BranchResponse.model_validate(
        await service.branch_for_merchant(db, merchant_id, branch_id)
    )


@platform_router.patch("/{branch_id}", dependencies=WRITE)
async def update_branch(
    merchant_id: UUID, branch_id: UUID, data: BranchUpdate, admin: PlatformAdmin, db: DB
) -> BranchResponse:
    return await service.update_branch(db, merchant_id, branch_id, data, actor=admin)


@platform_router.put("/{branch_id}/status", dependencies=WRITE)
async def set_branch_status(
    merchant_id: UUID, branch_id: UUID, data: UserStatus, admin: PlatformAdmin, db: DB
) -> BranchResponse:
    return await service.set_branch_status(
        db, admin.claims, merchant_id, branch_id, data.is_active
    )


@tenant_router.get("")
async def list_own_branches(
    owner: MerchantOwner,
    filters: Annotated[BranchFilters, Query()],
    db: DB,
) -> PaginatedResponse[BranchResponse]:
    return await service.list_branches(db, merchant_scope(owner), filters)


@tenant_router.get("/{branch_id}")
async def get_own_branch(branch_id: UUID, user: ActiveUser, db: DB) -> BranchResponse:
    if user.profile.role not in {RoleName.MERCHANT_OWNER, RoleName.EMPLOYEE}:
        raise HTTPException(403, "Insufficient authorization.")
    employee = user.profile.role == RoleName.EMPLOYEE
    if employee:
        _can_read_branch(user)
        if user.profile.branch_id != branch_id:
            raise HTTPException(404, "Branch not found.")
    branch = await service.branch_for_merchant(
        db, merchant_scope(user), branch_id, active_only=employee
    )
    return BranchResponse.model_validate(branch)


@tenant_router.patch(
    "/{branch_id}", dependencies=[Depends(require_merchant_owner), *WRITE]
)
async def update_own_branch(
    branch_id: UUID, data: BranchUpdate, owner: MerchantOwner, db: DB
) -> BranchResponse:
    return await service.update_branch(
        db, merchant_scope(owner), branch_id, data, actor=owner
    )

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from app.db.database import DB
from app.features.auth.cookies import require_trusted_origin
from app.features.authorization.dependency import (
    MerchantOwner,
    merchant_scope,
    require_merchant_owner,
)
from app.features.users import employee_service as service
from app.features.users.employee_schema import (
    AssignablePermission,
    BranchAssignment,
    EmployeeCreate,
    EmployeeFilters,
    EmployeeRow,
    PermissionAssignment,
)
from app.features.users.schema import (
    IdentityResponse,
    PasswordReplacement,
    UserProfilePatch,
    UserResponse,
    UserStatus,
)
from app.shared.pagination import PaginatedResponse

router = APIRouter(
    prefix="/my/employees",
    tags=["Employees"],
    dependencies=[Depends(require_merchant_owner)],
)
WRITE = [Depends(require_trusted_origin)]


@router.get("")
async def list_employees(
    owner: MerchantOwner,
    filters: Annotated[EmployeeFilters, Query()],
    db: DB,
) -> PaginatedResponse[EmployeeRow]:
    return await service.list_employees(db, merchant_scope(owner), filters)


@router.post("", status_code=201, dependencies=WRITE)
async def create_employee(
    data: EmployeeCreate, owner: MerchantOwner, db: DB
) -> UserResponse:
    return await service.create_employee(db, merchant_scope(owner), owner.claims, data)


@router.get("/assignable-permissions")
async def list_assignable_permissions(db: DB) -> list[AssignablePermission]:
    return await service.assignable_permissions(db)


@router.get("/{user_id}")
async def get_employee(user_id: UUID, owner: MerchantOwner, db: DB) -> IdentityResponse:
    return await service.get_employee(db, merchant_scope(owner), user_id)


@router.patch("/{user_id}", dependencies=WRITE)
async def update_employee(
    user_id: UUID, data: UserProfilePatch, owner: MerchantOwner, db: DB
) -> UserResponse:
    return await service.update_employee(
        db, merchant_scope(owner), owner.claims, user_id, data
    )


@router.put("/{user_id}/branch", dependencies=WRITE)
async def assign_branch(
    user_id: UUID, data: BranchAssignment, owner: MerchantOwner, db: DB
) -> UserResponse:
    return await service.assign_branch(
        db, merchant_scope(owner), owner.claims, user_id, data.branch_id
    )


@router.put("/{user_id}/permissions", dependencies=WRITE)
async def set_employee_permissions(
    user_id: UUID,
    data: PermissionAssignment,
    owner: MerchantOwner,
    db: DB,
) -> IdentityResponse:
    return await service.set_employee_permissions(
        db, merchant_scope(owner), owner.claims, user_id, data.permissions
    )


@router.put("/{user_id}/password", status_code=204, dependencies=WRITE)
async def reset_employee_password(
    user_id: UUID, data: PasswordReplacement, owner: MerchantOwner, db: DB
) -> Response:
    await service.reset_employee_password(
        db,
        merchant_scope(owner),
        owner.claims,
        user_id,
        data.new_password.get_secret_value(),
    )
    return Response(status_code=204)


@router.put("/{user_id}/status", dependencies=WRITE)
async def set_employee_status(
    user_id: UUID, data: UserStatus, owner: MerchantOwner, db: DB
) -> UserResponse:
    return await service.set_employee_status(
        db, merchant_scope(owner), owner.claims, user_id, data.is_active
    )

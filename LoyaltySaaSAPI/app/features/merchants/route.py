from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile

from app.db.database import DB
from app.features.auth.cookies import require_trusted_origin
from app.features.auth.dependency import ActiveUser
from app.features.authorization.dependency import (
    MerchantOwner,
    PlatformAdmin,
    merchant_scope,
    require_merchant_owner,
    require_platform_admin,
    require_roles,
)
from app.features.authorization.registry import RoleName
from app.features.merchants import branding, logos, service
from app.features.merchants.schema import (
    EmployeeWorkspaceNames,
    MerchantAdminPatch,
    MerchantCreate,
    MerchantCreated,
    MerchantFilters,
    MerchantOwnerPatch,
    MerchantResponse,
    OwnerWorkspaceMerchant,
)
from app.features.users.schema import UserResponse, UserStatus
from app.features.users.service import get_owner_for_merchant
from app.shared.pagination import PaginatedResponse

LogoFile = Annotated[UploadFile, File(description="A PNG or JPEG logo up to 4 MiB")]
WRITE = [Depends(require_trusted_origin)]
LOGO_RESPONSE = {
    200: {"content": {"image/png": {}}},
    404: {"description": "Logo not found"},
}
platform_router = APIRouter(
    prefix="/merchants",
    tags=["Platform Merchants"],
    dependencies=[Depends(require_platform_admin)],
)
owner_router = APIRouter(
    prefix="/my/merchant",
    tags=["Merchant"],
    dependencies=[Depends(require_merchant_owner)],
)
employee_branding_router = APIRouter(
    prefix="/my/merchant/branding",
    tags=["Merchant"],
    dependencies=[Depends(require_roles(RoleName.EMPLOYEE))],
)


@employee_branding_router.get("")
async def get_employee_workspace_names(
    employee: ActiveUser, db: DB
) -> EmployeeWorkspaceNames:
    """Read display names for the signed-in employee's merchant and assigned branch."""
    return await branding.read_employee_workspace_names(db, employee)


@employee_branding_router.get("/logo", responses=LOGO_RESPONSE, response_class=Response)
async def get_employee_merchant_logo(employee: ActiveUser, db: DB) -> Response:
    """Read the logo of the signed-in employee's assigned merchant."""
    return Response(
        await logos.read_employee_logo(db, employee), media_type="image/png"
    )


@platform_router.post("", status_code=201, dependencies=WRITE)
async def create_merchant(
    data: MerchantCreate, admin: PlatformAdmin, db: DB
) -> MerchantCreated:
    return await service.create_merchant(db, admin.claims, data)


@platform_router.get("")
async def list_merchants(
    filters: Annotated[MerchantFilters, Query()], db: DB
) -> PaginatedResponse[MerchantResponse]:
    return await service.list_merchants(db, filters)


@platform_router.get("/{merchant_id}")
async def get_merchant(merchant_id: UUID, db: DB) -> MerchantResponse:
    return await service.get_merchant(db, merchant_id)


@platform_router.get(
    "/{merchant_id}/owner", responses={404: {"description": "Merchant Owner not found"}}
)
async def get_assigned_owner(merchant_id: UUID, db: DB) -> UserResponse:
    """Read the single Merchant Owner assigned to a merchant."""
    return await get_owner_for_merchant(db, merchant_id)


@platform_router.patch("/{merchant_id}", dependencies=WRITE)
async def update_merchant(
    merchant_id: UUID, data: MerchantAdminPatch, admin: PlatformAdmin, db: DB
) -> MerchantResponse:
    return await service.update_merchant(db, merchant_id, data, actor=admin)


@platform_router.put("/{merchant_id}/status", dependencies=WRITE)
async def set_merchant_status(
    merchant_id: UUID, data: UserStatus, admin: PlatformAdmin, db: DB
) -> MerchantResponse:
    return await service.set_merchant_status(
        db, admin.claims, merchant_id, data.is_active
    )


@platform_router.get(
    "/{merchant_id}/logo", responses=LOGO_RESPONSE, response_class=Response
)
async def get_logo(merchant_id: UUID, admin: PlatformAdmin, db: DB) -> Response:
    return Response(
        await logos.read_logo(db, merchant_id, actor=admin), media_type="image/png"
    )


@platform_router.put("/{merchant_id}/logo", dependencies=WRITE)
async def put_logo(
    merchant_id: UUID, file: LogoFile, admin: PlatformAdmin, db: DB
) -> MerchantResponse:
    return await logos.replace_logo(db, merchant_id, file, actor=admin)


@owner_router.get("")
async def get_own_merchant(owner: MerchantOwner, db: DB) -> OwnerWorkspaceMerchant:
    return await service.get_owner_workspace(db, merchant_scope(owner))


@owner_router.patch("", dependencies=WRITE)
async def update_own_merchant(
    data: MerchantOwnerPatch, owner: MerchantOwner, db: DB
) -> MerchantResponse:
    return await service.update_merchant(db, merchant_scope(owner), data, actor=owner)


@owner_router.get("/logo", responses=LOGO_RESPONSE, response_class=Response)
async def get_own_logo(owner: MerchantOwner, db: DB) -> Response:
    return Response(
        await logos.read_logo(db, merchant_scope(owner), actor=owner),
        media_type="image/png",
    )


@owner_router.put("/logo", dependencies=WRITE)
async def put_own_logo(
    file: LogoFile, owner: MerchantOwner, db: DB
) -> MerchantResponse:
    return await logos.replace_logo(db, merchant_scope(owner), file, actor=owner)

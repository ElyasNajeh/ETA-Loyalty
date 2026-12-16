from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.db import get_db
from app.features.admins import service
from app.features.admins.model import Admin
from app.features.admins.schema import AdminCreate, AdminFilters, AdminResponse, AdminUpdate
from app.features.auth.dependency import CurrentAdmin, get_current_admin
from app.shared.pagination import PaginatedResponse

router = APIRouter(
    prefix="/admins",
    tags=["Admins"],
    dependencies=[Depends(get_current_admin)],
    responses={401: {"description": "Authentication required"}},
)

DB = Annotated[AsyncSession, Depends(get_db)]
AdminID = Annotated[int, Path(gt=0)]


@router.get("", response_model=PaginatedResponse[AdminResponse], summary="List admins")
async def list_admins(
    filters: Annotated[AdminFilters, Query()], db: DB
) -> PaginatedResponse[AdminResponse]:
    return await service.list_admins(db, filters)


@router.get(
    "/{id}", response_model=AdminResponse, summary="Get an admin",
    responses={404: {"description": "Admin not found"}},
)
async def get_admin(id: AdminID, db: DB) -> Admin:
    return await service.get_admin(db, id)


@router.post(
    "", status_code=status.HTTP_201_CREATED, response_model=AdminResponse,
    summary="Create an admin", responses={409: {"description": "Duplicate username or email"}},
)
async def create_admin(data: AdminCreate, db: DB) -> Admin:
    return await service.create_admin(db, data)


@router.put(
    "/{id}", response_model=AdminResponse, summary="Update an admin",
    responses={
        404: {"description": "Admin not found"},
        409: {"description": "Duplicate username or email"},
        403: {"description": "Personal password changes require verification"},
    },
)
async def update_admin(id: AdminID, data: AdminUpdate, db: DB, current_admin: CurrentAdmin) -> Admin:
    if id == current_admin.id and data.password is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Use the verified personal password change.")
    return await service.update_admin(db, id, data)


@router.delete(
    "/{id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None,
    summary="Delete an admin",
    responses={
        404: {"description": "Admin not found"},
        409: {"description": "Self-deletion or deletion of the last admin is prohibited"},
    },
)
async def delete_admin(id: AdminID, current_admin: CurrentAdmin, db: DB) -> Response:
    await service.delete_admin(db, id, current_admin.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)

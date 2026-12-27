import logging
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.core.logging import log_event
from app.core.security import TokenClaims, hash_password
from app.features.auth.sessions import revoke_user_sessions
from app.features.authorization import registry
from app.features.authorization.model import Permission, UserPermission
from app.features.authorization.registry import RoleName
from app.features.authorization.service import effective_permissions
from app.features.authorization.staff import lock_owner_merchant
from app.features.branches.model import Branch
from app.features.branches.service import branch_for_merchant
from app.features.subscriptions.access import require_coverage
from app.features.users.employee_schema import (
    AssignablePermission,
    EmployeeCreate,
    EmployeeFilters,
    EmployeeRow,
)
from app.features.users.model import EMPLOYEE_ROLE, USER_PROFILE_COLUMNS, User
from app.features.users.schema import IdentityResponse, UserProfilePatch, UserResponse
from app.features.users.service import (
    duplicate_user_error,
    insert_account,
    user_listing,
    user_response,
    write_password,
)
from app.shared import crud
from app.shared.pagination import PaginatedResponse, paginate


async def _employee(
    db: AsyncSession, merchant_id: UUID, user_id: UUID, *, lock: bool = False
) -> User:
    query = (
        select(User)
        .options(load_only(*USER_PROFILE_COLUMNS))
        .where(
            User.merchant_id == merchant_id,
            User.id == user_id,
            User.role_id == EMPLOYEE_ROLE,
        )
    )
    user = await db.scalar(query.with_for_update() if lock else query)
    if user is None:
        raise HTTPException(404, "Employee not found.")
    return user


async def list_employees(
    db: AsyncSession, merchant_id: UUID, filters: EmployeeFilters
) -> PaginatedResponse[EmployeeRow]:
    query = (
        user_listing(filters, RoleName.EMPLOYEE)
        .where(User.merchant_id == merchant_id)
        .join(
            Branch,
            (Branch.id == User.branch_id) & (Branch.merchant_id == User.merchant_id),
        )
        .add_columns(
            Branch.name.label("branch_name"),
            Branch.name_ar.label("branch_name_ar"),
            Branch.name_en.label("branch_name_en"),
        )
    )
    if filters.branch_id is not None:
        query = query.where(User.branch_id == filters.branch_id)
    page = await paginate(
        db,
        query,
        EmployeeRow,
        page=filters.page,
        page_size=filters.page_size,
        use_mappings=True,
    )
    if page.items:
        by_user = {item.id: item for item in page.items}
        permissions = await db.execute(
            select(UserPermission.user_id, Permission.code)
            .join(
                Permission,
                Permission.id == UserPermission.permission_id,
            )
            .where(
                UserPermission.user_id.in_(by_user),
                Permission.code.in_(tuple(registry.PERMISSIONS)),
            )
            .order_by(Permission.code)
        )
        for user_id, code in permissions:
            by_user[user_id].permissions.append(code)
    return page


async def get_employee(
    db: AsyncSession, merchant_id: UUID, user_id: UUID
) -> IdentityResponse:
    user = await _employee(db, merchant_id, user_id)
    permissions = await effective_permissions(db, user.id, RoleName.EMPLOYEE)
    return IdentityResponse(
        **user_response(user, RoleName.EMPLOYEE).model_dump(), permissions=permissions
    )


async def create_employee(
    db: AsyncSession, merchant_id: UUID, owner: TokenClaims, data: EmployeeCreate
) -> UserResponse:
    password_hash = await hash_password(data.password.get_secret_value())
    try:
        async with db.begin():
            await lock_owner_merchant(db, merchant_id, owner)
            await branch_for_merchant(
                db, merchant_id, data.branch_id, lock=True, active_only=True
            )
            await require_coverage(db, merchant_id, data.branch_id)
            user = await insert_account(
                db,
                data,
                password_hash,
                RoleName.EMPLOYEE,
                merchant_id=merchant_id,
                branch_id=data.branch_id,
            )
    except IntegrityError as exc:
        if error := duplicate_user_error(exc):
            raise error from exc
        raise
    log_event(logging.INFO, "employee_created")
    return user_response(user, RoleName.EMPLOYEE)


async def update_employee(
    db: AsyncSession,
    merchant_id: UUID,
    owner: TokenClaims,
    user_id: UUID,
    data: UserProfilePatch,
) -> UserResponse:
    try:
        async with db.begin():
            await lock_owner_merchant(db, merchant_id, owner)
            user = await _employee(db, merchant_id, user_id, lock=True)
            await crud.update(
                db,
                user,
                data.model_dump(exclude_unset=True),
                allowed_fields=UserProfilePatch.model_fields.keys(),
            )
    except IntegrityError as exc:
        if error := duplicate_user_error(exc):
            raise error from exc
        raise
    return user_response(user, RoleName.EMPLOYEE)


async def assign_branch(
    db: AsyncSession,
    merchant_id: UUID,
    owner: TokenClaims,
    user_id: UUID,
    branch_id: UUID,
) -> UserResponse:
    async with db.begin():
        await lock_owner_merchant(db, merchant_id, owner)
        await branch_for_merchant(
            db, merchant_id, branch_id, lock=True, active_only=True
        )
        await require_coverage(db, merchant_id, branch_id)
        user = await _employee(db, merchant_id, user_id, lock=True)
        if user.branch_id != branch_id:
            await crud.update(
                db, user, {"branch_id": branch_id}, allowed_fields={"branch_id"}
            )
            await revoke_user_sessions(db, user.id)
    return user_response(user, RoleName.EMPLOYEE)


async def assignable_permissions(db: AsyncSession) -> list[AssignablePermission]:
    result = await db.execute(
        select(Permission.code, Permission.name, Permission.description)
        .where(Permission.code.in_(tuple(registry.PERMISSIONS)))
        .order_by(Permission.code)
    )
    return [AssignablePermission.model_validate(row) for row in result.mappings()]


async def set_employee_permissions(
    db: AsyncSession,
    merchant_id: UUID,
    owner: TokenClaims,
    user_id: UUID,
    codes: list[str],
) -> IdentityResponse:
    async with db.begin():
        await lock_owner_merchant(db, merchant_id, owner)
        user = await _employee(db, merchant_id, user_id, lock=True)
        if any(code not in registry.PERMISSIONS for code in codes):
            raise HTTPException(422, "One or more permissions are not assignable.")
        wanted = (
            set(
                await db.scalars(
                    select(Permission.id).where(Permission.code.in_(codes))
                )
            )
            if codes
            else set()
        )
        if len(wanted) != len(codes):
            raise HTTPException(422, "One or more permissions are not assignable.")
        current = set(
            await db.scalars(
                select(UserPermission.permission_id).where(
                    UserPermission.user_id == user.id
                )
            )
        )
        if removed := current - wanted:
            await db.execute(
                delete(UserPermission).where(
                    UserPermission.user_id == user.id,
                    UserPermission.permission_id.in_(removed),
                )
            )
        db.add_all(
            UserPermission(user_id=user.id, permission_id=pid, granted_by=owner.user_id)
            for pid in wanted - current
        )
    log_event(logging.INFO, "employee_permissions_updated")
    return IdentityResponse(
        **user_response(user, RoleName.EMPLOYEE).model_dump(), permissions=sorted(codes)
    )


async def set_employee_status(
    db: AsyncSession,
    merchant_id: UUID,
    owner: TokenClaims,
    user_id: UUID,
    active: bool,
) -> UserResponse:
    async with db.begin():
        await lock_owner_merchant(db, merchant_id, owner)
        user = await _employee(db, merchant_id, user_id, lock=True)
        await crud.update(db, user, {"is_active": active}, allowed_fields={"is_active"})
        if not active:
            await revoke_user_sessions(db, user.id)
    log_event(logging.INFO, "employee_status_updated", active=active)
    return user_response(user, RoleName.EMPLOYEE)


async def reset_employee_password(
    db: AsyncSession,
    merchant_id: UUID,
    owner: TokenClaims,
    user_id: UUID,
    password: str,
) -> None:
    password_hash = await hash_password(password)
    async with db.begin():
        await lock_owner_merchant(db, merchant_id, owner)
        user = await _employee(db, merchant_id, user_id, lock=True)
        await write_password(db, user, password_hash)
    log_event(logging.INFO, "employee_password_reset")

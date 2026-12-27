import logging
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import Select, func, literal, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.core.logging import log_event
from app.core.errors import APIError
from app.core.security import TokenClaims, hash_password
from app.features.auth.sessions import revoke_user_sessions
from app.features.authorization.registry import ROLE_IDS, RoleName
from app.features.authorization.staff import lock_role_session
from app.features.users.model import (
    CASE_COLLATION,
    EMAIL_INDEX,
    USER_PROFILE_COLUMNS,
    USERNAME_INDEX,
    User,
)
from app.features.users.schema import (
    UserFilters,
    UserInput,
    UserProfilePatch,
    UserResponse,
)
from app.shared import crud
from app.shared.pagination import PaginatedResponse, paginate

_OWNER_ROLE_ID = ROLE_IDS[RoleName.MERCHANT_OWNER]


def user_response(user: User, role: RoleName) -> UserResponse:
    return UserResponse(
        id=user.id,
        full_name=user.full_name,
        username=user.username,
        email=user.email,
        role=role,
        is_active=user.is_active,
        created_at=user.created_at,
        updated_at=user.updated_at,
        merchant_id=user.merchant_id,
        branch_id=user.branch_id,
    )


def user_listing(filters: UserFilters, role: RoleName) -> Select:
    columns = {
        "id": User.id,
        "username": User.username,
        "email": User.email,
        "full_name": User.full_name,
        "created_at": User.created_at,
    }
    sort_column = columns[filters.sort_by]
    primary_order = (
        sort_column.desc() if filters.sort_direction == "desc" else sort_column.asc()
    )
    query = (
        select(*USER_PROFILE_COLUMNS, literal(role.value).label("role"))
        .where(
            User.role_id == ROLE_IDS[role],
        )
        .order_by(primary_order)
    )
    if filters.sort_by != "id":
        query = query.order_by(User.id)
    if filters.is_active is not None:
        query = query.where(User.is_active.is_(filters.is_active))
    if term := (filters.search or "").strip():
        query = query.where(
            or_(
                User.username.collate(CASE_COLLATION).icontains(
                    term.casefold(), autoescape=True
                ),
                User.email.collate(CASE_COLLATION).icontains(term, autoescape=True),
                User.full_name.collate(CASE_COLLATION).icontains(term, autoescape=True),
            )
        )
    return query


async def list_merchant_owners(
    db: AsyncSession, filters: UserFilters
) -> PaginatedResponse[UserResponse]:
    return await paginate(
        db,
        user_listing(filters, RoleName.MERCHANT_OWNER),
        UserResponse,
        page=filters.page,
        page_size=filters.page_size,
        use_mappings=True,
    )


async def _merchant_owner(
    db: AsyncSession, user_id: UUID, *, lock: bool = False
) -> User:
    statement = (
        select(User)
        .options(load_only(*USER_PROFILE_COLUMNS))
        .where(
            User.id == user_id,
            User.role_id == _OWNER_ROLE_ID,
        )
    )
    user = await db.scalar(statement.with_for_update() if lock else statement)
    if user is None:
        raise HTTPException(404, "Merchant Owner not found.")
    return user


async def get_merchant_owner(db: AsyncSession, user_id: UUID) -> UserResponse:
    return user_response(await _merchant_owner(db, user_id), RoleName.MERCHANT_OWNER)


async def get_owner_for_merchant(db: AsyncSession, merchant_id: UUID) -> UserResponse:
    user = await db.scalar(
        select(User)
        .options(load_only(*USER_PROFILE_COLUMNS))
        .where(
            User.merchant_id == merchant_id,
            User.role_id == _OWNER_ROLE_ID,
        )
    )
    if user is None:
        raise HTTPException(404, "Merchant Owner not found.")
    return user_response(user, RoleName.MERCHANT_OWNER)


def duplicate_user_error(exc: IntegrityError) -> HTTPException | None:
    if getattr(exc.orig, "sqlstate", None) != "23505":
        return None
    constraint = getattr(exc.orig.__cause__, "constraint_name", None)
    if constraint == USERNAME_INDEX:
        return APIError(409, "USERNAME_IN_USE", "Username already exists.")
    if constraint == EMAIL_INDEX:
        return APIError(409, "EMAIL_IN_USE", "Email already exists.")
    return None


async def insert_account(
    db: AsyncSession,
    data: UserInput,
    password_hash: str,
    role: RoleName,
    *,
    merchant_id: UUID | None = None,
    branch_id: UUID | None = None,
) -> User:
    return await crud.create(
        db,
        User(
            username=data.username,
            full_name=data.full_name,
            email=data.email,
            password_hash=password_hash,
            role_id=ROLE_IDS[role],
            merchant_id=merchant_id,
            branch_id=branch_id,
        ),
    )


async def create_account(
    db: AsyncSession, data: UserInput, password: str, role: RoleName
) -> UserResponse:
    password_hash = await hash_password(password)
    try:
        async with db.begin():
            user = await insert_account(db, data, password_hash, role)
    except IntegrityError as exc:
        if error := duplicate_user_error(exc):
            raise error from exc
        raise
    log_event(logging.INFO, "administrative_account_created", role=role)
    return user_response(user, role)


async def update_merchant_owner(
    db: AsyncSession,
    admin: TokenClaims,
    user_id: UUID,
    data: UserProfilePatch,
) -> UserResponse:
    try:
        async with db.begin():
            await lock_role_session(db, admin, RoleName.SUPER_ADMIN)
            user = await _merchant_owner(db, user_id, lock=True)
            await crud.update(
                db,
                user,
                data.model_dump(exclude_unset=True),
                allowed_fields={"username", "email", "full_name"},
            )
    except IntegrityError as exc:
        if error := duplicate_user_error(exc):
            raise error from exc
        raise
    return user_response(user, RoleName.MERCHANT_OWNER)


async def set_merchant_owner_status(
    db: AsyncSession, admin: TokenClaims, user_id: UUID, active: bool
) -> UserResponse:
    async with db.begin():
        await lock_role_session(db, admin, RoleName.SUPER_ADMIN)
        user = await _merchant_owner(db, user_id, lock=True)
        await crud.update(db, user, {"is_active": active}, allowed_fields={"is_active"})
        if not active:
            await revoke_user_sessions(db, user.id)
    log_event(logging.INFO, "merchant_owner_status_updated", active=active)
    return user_response(user, RoleName.MERCHANT_OWNER)


async def write_password(db: AsyncSession, user: User, password_hash: str) -> None:
    user.password_hash = password_hash
    await revoke_user_sessions(db, user.id)


async def reset_merchant_owner_password(
    db: AsyncSession, admin: TokenClaims, user_id: UUID, password: str
) -> None:
    replacement = await hash_password(password)
    async with db.begin():
        await lock_role_session(db, admin, RoleName.SUPER_ADMIN)
        user = await _merchant_owner(db, user_id, lock=True)
        await write_password(db, user, replacement)
    log_event(logging.INFO, "merchant_owner_password_reset")


async def reset_super_admin_password(
    db: AsyncSession, username: str, password: str
) -> None:
    replacement = await hash_password(password)
    async with db.begin():
        user = await db.scalar(
            select(User)
            .where(
                func.lower(User.username.collate(CASE_COLLATION)) == username,
                User.role_id == ROLE_IDS[RoleName.SUPER_ADMIN],
            )
            .with_for_update()
        )
        if user is None:
            raise HTTPException(404, "Super Admin not found.")
        await write_password(db, user, replacement)
    log_event(logging.INFO, "super_admin_password_reset")

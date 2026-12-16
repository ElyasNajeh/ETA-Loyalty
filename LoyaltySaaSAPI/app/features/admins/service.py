from fastapi import HTTPException, status
from sqlalchemy import Select, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.core.security import hash_password
from app.features.admins.model import CASE_COLLATION, EMAIL_INDEX, USERNAME_INDEX, Admin
from app.features.admins.schema import AdminCreate, AdminFilters, AdminResponse, AdminUpdate
from app.features.auth.service import revoke_admin_sessions
from app.shared import crud
from app.shared.pagination import PaginatedResponse, paginate

_MAX_INTEGER_ID = 2_147_483_647


def _search_admins(search: str | None) -> Select[tuple[Admin]]:
    statement = select(Admin).options(load_only(
        Admin.id, Admin.username, Admin.email, Admin.created_at, Admin.updated_at
    )).order_by(Admin.id)
    term = (search or "").strip()
    if not term:
        return statement
    return statement.where(
        or_(
            Admin.username.collate(CASE_COLLATION).icontains(term, autoescape=True),
            Admin.email.collate(CASE_COLLATION).icontains(term, autoescape=True),
        )
    )


async def list_admins(
    db: AsyncSession, filters: AdminFilters
) -> PaginatedResponse[AdminResponse]:
    return await paginate(
        db, _search_admins(filters.search), AdminResponse,
        page=filters.page, page_size=filters.page_size,
    )


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "Admin not found.")


async def get_admin(db: AsyncSession, admin_id: int) -> Admin:
    if admin_id > _MAX_INTEGER_ID:
        raise _not_found()
    admin = await crud.get_by_id(db, Admin, admin_id)
    if admin is None:
        raise _not_found()
    return admin


def _duplicate_error(exc: IntegrityError) -> HTTPException | None:
    if getattr(exc.orig, "sqlstate", None) != "23505":
        return None
    constraint = getattr(exc.orig.__cause__, "constraint_name", None)
    if constraint == USERNAME_INDEX:
        return HTTPException(status.HTTP_409_CONFLICT, "Username already exists.")
    if constraint == EMAIL_INDEX:
        return HTTPException(status.HTTP_409_CONFLICT, "Email already exists.")
    return None


async def create_admin(db: AsyncSession, data: AdminCreate) -> Admin:
    password_hash = await hash_password(data.password.get_secret_value())
    try:
        async with db.begin():
            admin = await crud.create(
                db, Admin(username=data.username, email=data.email, password_hash=password_hash)
            )
    except IntegrityError as exc:
        error = _duplicate_error(exc)
        if error is not None:
            raise error from exc
        raise
    return admin


async def update_admin(db: AsyncSession, admin_id: int, data: AdminUpdate) -> Admin:
    if admin_id > _MAX_INTEGER_ID:
        raise _not_found()
    values = {"username": data.username, "email": data.email}
    if data.password is not None:
        values["password_hash"] = await hash_password(data.password.get_secret_value())

    try:
        async with db.begin():
            admin = await db.get(Admin, admin_id, with_for_update=True)
            if admin is None:
                raise _not_found()
            await crud.update(
                db, admin, values, allowed_fields={"username", "email", "password_hash"}
            )
            if data.password is not None:
                await revoke_admin_sessions(db, admin_id)
    except IntegrityError as exc:
        error = _duplicate_error(exc)
        if error is not None:
            raise error from exc
        raise
    return admin


async def delete_admin(db: AsyncSession, admin_id: int, current_admin_id: int) -> None:
    if admin_id == current_admin_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "You cannot delete your own account.")

    async with db.begin():
        # Lock in a stable order so concurrent deletes agree on the remaining admins.
        admins = (await db.scalars(
            select(Admin).options(load_only(Admin.id)).order_by(Admin.id).with_for_update()
        )).all()
        admin = next((item for item in admins if item.id == admin_id), None)
        if admin is None:
            raise _not_found()
        if len(admins) == 1:
            raise HTTPException(status.HTTP_409_CONFLICT, "The last admin cannot be deleted.")
        await crud.delete(db, admin)

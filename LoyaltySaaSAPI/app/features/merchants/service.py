import logging
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import log_event
from app.core.errors import APIError
from app.core.security import TokenClaims, hash_password
from app.features.auth.dependency import UserSession
from app.features.auth.sessions import revoke_scope_sessions
from app.features.authorization.registry import RoleName
from app.features.authorization.staff import lock_owner_merchant, lock_role_session
from app.features.authorization.tenant import lock_merchant
from app.features.branches.schema import BranchResponse
from app.features.branches.service import insert_branch
from app.features.loyalty.model import LoyaltySettings
from app.features.merchants.model import Merchant
from app.features.merchants.schema import (
    MerchantAdminPatch,
    MerchantCreate,
    MerchantCreated,
    MerchantDetails,
    MerchantFilters,
    MerchantOwnerPatch,
    MerchantResponse,
    OwnerWorkspaceMerchant,
)
from app.features.subscriptions import service as subscriptions
from app.features.subscriptions.schema import NewMerchantPaid, NewMerchantTrial
from app.features.users.service import (
    duplicate_user_error,
    insert_account,
    user_response,
)
from app.shared import crud
from app.shared.bilingual import bilingual_values, translated_search, translated_sort
from app.shared.pagination import PaginatedResponse, paginate


def _merchant_conflict(exc: IntegrityError) -> HTTPException | None:
    if getattr(exc.orig, "sqlstate", None) == "23505":
        if getattr(exc.orig.__cause__, "constraint_name", None) == "merchants_slug_key":
            return APIError(
                409, "MERCHANT_SLUG_IN_USE", "Merchant slug already exists."
            )
    return duplicate_user_error(exc)


async def create_merchant(
    db: AsyncSession, admin: TokenClaims, data: MerchantCreate
) -> MerchantCreated:
    password_hash = await hash_password(data.owner.password.get_secret_value())
    subscription = payment = None
    try:
        async with db.begin():
            await lock_role_session(db, admin, RoleName.SUPER_ADMIN)
            values = bilingual_values(
                data.model_dump(include=set(MerchantDetails.model_fields)),
                required=("name", "business_type"),
                optional=("description",),
            )
            merchant = await crud.create(db, Merchant(**values))
            owner = await insert_account(
                db,
                data.owner,
                password_hash,
                RoleName.MERCHANT_OWNER,
                merchant_id=merchant.id,
            )
            branch = await insert_branch(db, merchant.id, data.first_branch)
            if isinstance(data.subscription, NewMerchantTrial):
                subscription = await subscriptions.activate_trial(
                    db, merchant.id, admin.user_id, data.subscription.days, [branch.id]
                )
            if isinstance(data.subscription, NewMerchantPaid):
                confirmed = await subscriptions.confirm_new_merchant(
                    db, merchant.id, branch.id, admin.user_id, data.subscription
                )
                subscription, payment = confirmed.subscription, confirmed.payment
    except IntegrityError as exc:
        if error := _merchant_conflict(exc):
            raise error from exc
        raise
    log_event(logging.INFO, "merchant_created")
    return MerchantCreated(
        **MerchantResponse.model_validate(merchant).model_dump(),
        owner=user_response(owner, RoleName.MERCHANT_OWNER),
        first_branch=BranchResponse.model_validate(branch),
        subscription=subscription,
        payment=payment,
    )


async def get_merchant(db: AsyncSession, merchant_id: UUID) -> MerchantResponse:
    merchant = await db.get(Merchant, merchant_id)
    if merchant is None:
        raise HTTPException(404, "Merchant not found.")
    return MerchantResponse.model_validate(merchant)


async def get_owner_workspace(
    db: AsyncSession, merchant_id: UUID
) -> OwnerWorkspaceMerchant:
    row = (
        await db.execute(
            select(Merchant, LoyaltySettings.program_type)
            .join(LoyaltySettings, LoyaltySettings.merchant_id == Merchant.id)
            .where(Merchant.id == merchant_id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Merchant workspace not found.")
    merchant, program_type = row
    return OwnerWorkspaceMerchant(
        **MerchantResponse.model_validate(merchant).model_dump(),
        program_type=program_type,
    )


async def list_merchants(
    db: AsyncSession, filters: MerchantFilters
) -> PaginatedResponse[MerchantResponse]:
    sort = (
        translated_sort(Merchant, "name", filters.sort_language)
        if filters.sort_by == "name"
        else getattr(Merchant, filters.sort_by)
    )
    order = sort.desc() if filters.sort_direction == "desc" else sort.asc()
    query = select(Merchant).order_by(order.nulls_last(), Merchant.id)
    if filters.is_active is not None:
        query = query.where(Merchant.is_active.is_(filters.is_active))
    if filters.business_type is not None:
        query = query.where(
            or_(
                Merchant.business_type == filters.business_type,
                Merchant.business_type_ar == filters.business_type,
            )
        )
    if filters.search:
        query = query.where(
            or_(
                translated_search(
                    Merchant, filters.search, "name", "description", "business_type"
                ),
                Merchant.slug.icontains(filters.search, autoescape=True),
            )
        )
    return await paginate(
        db, query, MerchantResponse, page=filters.page, page_size=filters.page_size
    )


async def update_merchant(
    db: AsyncSession,
    merchant_id: UUID,
    data: MerchantAdminPatch | MerchantOwnerPatch,
    *,
    actor: UserSession,
) -> MerchantResponse:
    try:
        async with db.begin():
            if actor.profile.role == RoleName.MERCHANT_OWNER:
                merchant = await lock_owner_merchant(
                    db, merchant_id, actor.claims, exclusive=True
                )
                allowed = MerchantOwnerPatch.model_fields.keys()
            else:
                await lock_role_session(db, actor.claims, RoleName.SUPER_ADMIN)
                merchant = await lock_merchant(
                    db, merchant_id, exclusive=True, active_only=False
                )
                allowed = MerchantAdminPatch.model_fields.keys()
            values = bilingual_values(
                data.model_dump(exclude_unset=True),
                previous=merchant,
                required=("name", "business_type"),
                optional=("description",),
            )
            await crud.update(
                db,
                merchant,
                values,
                allowed_fields=(*allowed, "name", "business_type", "description"),
            )
    except IntegrityError as exc:
        if error := _merchant_conflict(exc):
            raise error from exc
        raise
    return MerchantResponse.model_validate(merchant)


async def set_merchant_status(
    db: AsyncSession, admin: TokenClaims, merchant_id: UUID, active: bool
) -> MerchantResponse:
    async with db.begin():
        await lock_role_session(db, admin, RoleName.SUPER_ADMIN)
        merchant = await lock_merchant(
            db, merchant_id, exclusive=True, active_only=False
        )
        await crud.update(
            db, merchant, {"is_active": active}, allowed_fields={"is_active"}
        )
        if not active:
            await revoke_scope_sessions(db, merchant_id)
    log_event(logging.INFO, "merchant_status_updated", active=active)
    return MerchantResponse.model_validate(merchant)

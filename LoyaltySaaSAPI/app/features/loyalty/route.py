from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import DB
from app.core.redis import get_redis, limit_request
from app.features.audit.service import record
from app.features.auth.cookies import require_trusted_origin
from app.features.auth.dependency import ActiveUser, UserSession
from app.features.authorization.dependency import (
    MerchantOwner,
    merchant_scope,
    require_roles,
)
from app.features.authorization.registry import (
    LOYALTY_EARN,
    LOYALTY_REVERSE,
    LOYALTY_TRANSACTIONS_VIEW,
    RoleName,
)
from app.features.authorization.staff import lock_staff_scope, staff_scope
from app.features.loyalty import history, products, service
from app.features.loyalty.schema import (
    CustomerIdentity,
    CustomerLookup,
    EarnInput,
    LoyaltyStatistics,
    PreviewInput,
    PreviewResponse,
    ProgramSwitch,
    ProductFilters,
    ProductInput,
    ProductResponse,
    ReversalInput,
    SettingsPatch,
    SettingsResponse,
    TransactionFilters,
    TransactionResponse,
    TransactionsPage,
)
from app.shared.pagination import PaginatedResponse

Cache = Annotated[Redis, Depends(get_redis)]
Admin = Annotated[UserSession, Depends(require_roles(RoleName.SUPER_ADMIN))]
Filters = Annotated[TransactionFilters, Query()]
WRITE = [Depends(require_trusted_origin)]
CONFLICT = {
    409: {"description": "Loyalty state changed or the idempotency key conflicts."}
}

staff_router = APIRouter(
    prefix="/my/loyalty",
    tags=["Loyalty"],
    dependencies=[Depends(require_roles(RoleName.MERCHANT_OWNER, RoleName.EMPLOYEE))],
)
support_router = APIRouter(
    prefix="/merchants/{merchant_id}/loyalty", tags=["Loyalty Support"]
)


@staff_router.get("/settings")
async def merchant_settings(actor: ActiveUser, db: DB) -> SettingsResponse:
    if actor.profile.role == RoleName.MERCHANT_OWNER:
        return SettingsResponse.model_validate(
            await service.get_settings(db, merchant_scope(actor))
        )
    async with db.begin():
        scope = await lock_staff_scope(db, actor, LOYALTY_EARN)
        return SettingsResponse.model_validate(
            await service.get_settings(db, scope.merchant_id)
        )


@staff_router.patch("/settings", dependencies=WRITE)
async def update_settings(
    data: SettingsPatch, owner: MerchantOwner, db: DB, redis: Cache
) -> SettingsResponse:
    await limit_request(redis, "loyalty_settings", str(owner.profile.id), 30)
    return await service.change_settings(db, owner, data)


@staff_router.post("/settings/program", dependencies=WRITE)
async def switch_program(
    data: ProgramSwitch,
    owner: MerchantOwner,
    db: DB,
    redis: Cache,
) -> SettingsResponse:
    await limit_request(redis, "loyalty_settings", str(owner.profile.id), 30)
    return await service.switch_program(db, owner, data)


@staff_router.get("/products")
async def eligible_products(
    filters: Annotated[ProductFilters, Query()], actor: ActiveUser, db: DB
) -> PaginatedResponse[ProductResponse]:
    return await products.catalog(db, staff_scope(actor, LOYALTY_EARN), filters)


@staff_router.post("/products", status_code=201, dependencies=WRITE)
async def create_product(
    data: ProductInput, owner: MerchantOwner, db: DB
) -> ProductResponse:
    return await products.save_product(db, owner, merchant_scope(owner), data)


@staff_router.put("/products/{product_id}", dependencies=WRITE)
async def replace_product(
    product_id: UUID, data: ProductInput, owner: MerchantOwner, db: DB
) -> ProductResponse:
    return await products.save_product(
        db, owner, merchant_scope(owner), data, product_id
    )


@staff_router.post("/customer-lookup", dependencies=WRITE)
async def lookup_customer(
    data: CustomerLookup, actor: ActiveUser, db: DB, redis: Cache
) -> CustomerIdentity:
    """Identify an active merchant customer using a card code or an exact phone number."""
    scope = staff_scope(actor, LOYALTY_EARN)
    await limit_request(redis, "loyalty_lookup", str(scope.user_id), 60)
    return await service.lookup(db, scope, data.loyalty_code, phone=data.phone)


@staff_router.post("/earn/preview", dependencies=WRITE)
async def preview_earning(
    data: PreviewInput, actor: ActiveUser, db: DB, redis: Cache
) -> PreviewResponse:
    """Calculate a read-only preview for the selected customer and operation branch."""
    scope = staff_scope(actor, LOYALTY_EARN)
    await limit_request(redis, "loyalty_preview", str(scope.user_id), 120)
    return await service.preview(db, scope, data)


@staff_router.post(
    "/transactions", status_code=201, dependencies=WRITE, responses=CONFLICT
)
async def confirm_earning(
    data: EarnInput, actor: ActiveUser, db: DB, redis: Cache
) -> TransactionResponse:
    """Confirm an earning against the preview settings version and balance."""
    staff_scope(actor, LOYALTY_EARN)
    await limit_request(redis, "loyalty_confirm", str(actor.profile.id), 120)
    return await service.earn(db, actor, data)


@staff_router.get("/transactions")
async def merchant_transactions(
    filters: Filters, actor: ActiveUser, db: DB
) -> TransactionsPage:
    scope = staff_scope(actor, LOYALTY_TRANSACTIONS_VIEW)
    if scope.branch_id is not None and (
        filters.include_labels or filters.customer_search or filters.actor_search
    ):
        raise HTTPException(403, "Insufficient authorization.")
    return await history.list_transactions(
        db, scope.merchant_id, filters, branch_id=scope.branch_id
    )


@staff_router.get("/transactions/{transaction_id}")
async def merchant_transaction(
    transaction_id: UUID, actor: ActiveUser, db: DB
) -> TransactionResponse:
    scope = staff_scope(actor, LOYALTY_TRANSACTIONS_VIEW)
    return await history.transaction_detail(
        db, scope.merchant_id, transaction_id, branch_id=scope.branch_id
    )


@staff_router.post(
    "/transactions/{transaction_id}/reversals",
    status_code=201,
    dependencies=WRITE,
    responses=CONFLICT,
)
async def reverse_earning(
    transaction_id: UUID,
    data: ReversalInput,
    actor: ActiveUser,
    db: DB,
    redis: Cache,
) -> TransactionResponse:
    """Reverse an earning or redemption. Redemption reversals require confirmation about the reward benefit."""
    staff_scope(actor, LOYALTY_REVERSE)
    await limit_request(redis, "loyalty_reverse", str(actor.profile.id), 120)
    return await service.reverse(db, actor, transaction_id, data)


def _audit_support(
    db: AsyncSession,
    admin: UserSession,
    merchant_id: UUID,
    operation: str,
    transaction_id: UUID | None = None,
) -> None:
    record(
        db,
        actor_user_id=admin.profile.id,
        merchant_id=merchant_id,
        branch_id=None,
        action=f"loyalty.support_{operation}",
        entity_type="loyalty_transaction" if transaction_id else "merchant",
        entity_id=transaction_id or merchant_id,
        details={},
    )


@support_router.get("/settings")
async def support_settings(merchant_id: UUID, admin: Admin, db: DB) -> SettingsResponse:
    async with db.begin():
        result = SettingsResponse.model_validate(
            await service.get_settings(db, merchant_id)
        )
        _audit_support(db, admin, merchant_id, "settings")
    return result


@support_router.get("/statistics")
async def support_statistics(
    merchant_id: UUID, admin: Admin, db: DB
) -> LoyaltyStatistics:
    async with db.begin():
        await service.get_settings(db, merchant_id)
        result = await history.statistics(db, merchant_id)
        _audit_support(db, admin, merchant_id, "statistics")
    return result


@support_router.get("/transactions")
async def support_transactions(
    merchant_id: UUID,
    filters: Filters,
    admin: Admin,
    db: DB,
) -> PaginatedResponse[TransactionResponse]:
    async with db.begin():
        await service.get_settings(db, merchant_id)
        result = await history.list_transactions(db, merchant_id, filters)
        _audit_support(db, admin, merchant_id, "history")
    return result


@support_router.get("/transactions/{transaction_id}")
async def support_transaction(
    merchant_id: UUID, transaction_id: UUID, admin: Admin, db: DB
) -> TransactionResponse:
    async with db.begin():
        result = await history.transaction_detail(db, merchant_id, transaction_id)
        _audit_support(db, admin, merchant_id, "transaction", transaction_id)
    return result

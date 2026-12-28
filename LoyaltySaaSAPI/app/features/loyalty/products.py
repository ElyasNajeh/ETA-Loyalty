from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import APIError
from app.features.audit.service import record
from app.features.auth.dependency import UserSession
from app.features.authorization.staff import StaffScope, lock_owner_merchant
from app.features.branches.service import branch_for_merchant
from app.features.loyalty.model import EligibleProduct, ProgramType
from app.features.loyalty.schema import (
    MAX_RULE_POINTS,
    ProductFilters,
    ProductInput,
    ProductResponse,
)
from app.features.loyalty.service import get_settings, operation_branch
from app.shared import crud
from app.shared.bilingual import translated_search
from app.shared.pagination import PaginatedResponse, paginate


async def catalog(
    db: AsyncSession, scope: StaffScope, filters: ProductFilters
) -> PaginatedResponse[ProductResponse]:
    query = select(EligibleProduct).where(
        EligibleProduct.merchant_id == scope.merchant_id
    )
    if filters.for_earning or scope.branch_id is not None:
        branch = await operation_branch(db, scope, filters.branch_id, lock=False)
        query = query.where(
            EligibleProduct.is_active.is_(True),
            or_(
                EligibleProduct.branch_id.is_(None), EligibleProduct.branch_id == branch
            ),
        )
    elif filters.branch_id is not None:
        query = query.where(EligibleProduct.branch_id == filters.branch_id)
    if filters.is_active is not None:
        query = query.where(EligibleProduct.is_active == filters.is_active)
    if filters.search:
        query = query.where(translated_search(EligibleProduct, filters.search, "name"))
    order = (
        EligibleProduct.name.desc()
        if filters.sort_direction == "desc"
        else EligibleProduct.name.asc()
    )
    return await paginate(
        db,
        query.order_by(order, EligibleProduct.id),
        ProductResponse,
        page=filters.page,
        page_size=filters.page_size,
    )


async def save_product(
    db: AsyncSession,
    actor: UserSession,
    merchant_id: UUID,
    data: ProductInput,
    product_id: UUID | None = None,
) -> ProductResponse:
    async with db.begin():
        await lock_owner_merchant(db, merchant_id, actor.claims)
        if data.branch_id is not None:
            await branch_for_merchant(db, merchant_id, data.branch_id, active_only=True)
        program = await get_settings(db, merchant_id, lock=True, update_lock=True)
        if program.program_type != ProgramType.STAMPS:
            raise APIError(
                409,
                "INACTIVE_LOYALTY_UNIT",
                "Activate the stamp program to manage eligible products.",
            )
        if program.version == MAX_RULE_POINTS:
            raise HTTPException(409, "Loyalty settings version limit reached.")
        changes = {**data.model_dump(), "name": data.name_en}
        if product_id is None:
            product = await crud.create(
                db, EligibleProduct(merchant_id=merchant_id, **changes)
            )
        else:
            product = await db.scalar(
                select(EligibleProduct)
                .where(
                    EligibleProduct.id == product_id,
                    EligibleProduct.merchant_id == merchant_id,
                )
                .with_for_update()
            )
            if product is None:
                raise HTTPException(404, "Eligible product not found.")
            if all(value == getattr(product, key) for key, value in changes.items()):
                return ProductResponse.model_validate(product)
            await crud.update(db, product, changes, allowed_fields=changes)
        program.version += 1
        record(
            db,
            actor_user_id=actor.profile.id,
            merchant_id=merchant_id,
            branch_id=product.branch_id,
            action="loyalty.product_saved",
            entity_type="loyalty_product",
            entity_id=product.id,
            details={"active": product.is_active},
        )
        return ProductResponse.model_validate(product)

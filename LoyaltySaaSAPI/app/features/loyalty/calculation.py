from uuid import UUID

from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal, localcontext

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import APIError

from app.features.loyalty.model import (
    EarningMode,
    EligibleProduct,
    LoyaltySettings,
    ProgramType,
    RoundingMode,
)
from app.features.loyalty.schema import MAX_RULE_POINTS, PreviewInput, PurchasedProduct

_ROUNDING = {
    RoundingMode.FLOOR: ROUND_FLOOR,
    RoundingMode.ROUND: ROUND_HALF_UP,
    RoundingMode.CEIL: ROUND_CEILING,
}


def calculate_points(
    settings: LoyaltySettings,
    amount: Decimal | None,
    manual_points: int | None,
    purchase_quantity: int | None = None,
) -> int:
    mode = settings.earning_mode
    if amount is None and (
        mode == EarningMode.PURCHASE_BASED or settings.minimum_purchase_amount > 0
    ):
        raise HTTPException(
            422, "Purchase amount is required for this loyalty program."
        )
    if mode == EarningMode.MANUAL and manual_points is None:
        raise HTTPException(422, "Manual points are required for this loyalty program.")
    if mode != EarningMode.MANUAL and manual_points is not None:
        raise HTTPException(
            422, "This loyalty program calculates points automatically."
        )
    if (mode == EarningMode.QUANTITY_BASED) != (purchase_quantity is not None):
        raise HTTPException(
            422, "Purchased units are required only for quantity-based earning."
        )
    if manual_points == 0 and (
        settings.program_type != ProgramType.STAMPS or amount is None or amount <= 0
    ):
        raise HTTPException(
            422, "Zero manual stamps require a positive purchase amount."
        )
    if amount is not None and amount < settings.minimum_purchase_amount:
        return 0

    points = manual_points if manual_points is not None else settings.points_per_rule
    if purchase_quantity is not None:
        points *= purchase_quantity
    if mode == EarningMode.PURCHASE_BASED and amount is not None:
        # This precision covers the scaled NUMERIC inputs and keeps results adjacent to a tie distinct.
        with localcontext() as context:
            context.prec = 64
            raw = amount * settings.points_per_rule / settings.purchase_amount_per_rule
            points = int(
                raw.to_integral_value(rounding=_ROUNDING[settings.rounding_mode])
            )

    if settings.maximum_points_per_transaction is not None:
        points = min(points, settings.maximum_points_per_transaction)
    return points


async def resolve_purchase(
    db: AsyncSession, settings: LoyaltySettings, branch_id: UUID, data: PreviewInput
) -> tuple[int | None, list[PurchasedProduct]]:
    if settings.program_type == ProgramType.STAMPS and data.purchase_amount == 0:
        raise HTTPException(
            422, "A recorded stamp purchase requires a positive amount."
        )
    use_products = (
        settings.program_type == ProgramType.STAMPS
        and settings.earning_mode == EarningMode.QUANTITY_BASED
    )
    if not use_products:
        if data.products:
            raise HTTPException(
                422, "Products apply only to quantity-based stamp earning."
            )
        return data.purchase_quantity, []
    if (
        not data.products
        and data.purchase_quantity is None
        and data.purchase_amount is not None
        and data.purchase_amount > 0
    ):
        # A purchase containing no eligible products earns zero stamps.
        return 0, []
    if not data.products or data.purchase_quantity is not None:
        raise HTTPException(
            422, "Select eligible products and enter their purchased quantities."
        )
    ids = {line.product_id for line in data.products}
    quantity = sum(line.quantity for line in data.products)
    if len(ids) != len(data.products) or quantity > MAX_RULE_POINTS:
        raise HTTPException(
            422, "Choose each product once and use a supported total quantity."
        )
    rows = await db.scalars(
        select(EligibleProduct).where(
            EligibleProduct.merchant_id == settings.merchant_id,
            EligibleProduct.id.in_(ids),
            EligibleProduct.is_active.is_(True),
            or_(
                EligibleProduct.branch_id.is_(None),
                EligibleProduct.branch_id == branch_id,
            ),
        )
    )
    products = {row.id: row for row in rows}
    if len(products) != len(ids):
        raise APIError(
            422,
            "LOYALTY_PRODUCT_UNAVAILABLE",
            "A selected product is unavailable for this branch.",
        )
    return quantity, [
        PurchasedProduct(
            name=products[line.product_id].name,
            name_ar=products[line.product_id].name_ar,
            name_en=products[line.product_id].name_en,
            **line.model_dump(),
        )
        for line in data.products
    ]

from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal, localcontext

from fastapi import HTTPException

from app.features.loyalty.model import EarningMode, LoyaltySettings, RoundingMode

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

from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from hashlib import sha256
from hmac import compare_digest
from json import dumps
from uuid import UUID

from app.core.business_time import BUSINESS_ZONE
from app.core.security import scoped_digest
from app.features.subscriptions.access import SubscriptionRule
from app.features.subscriptions.model import PaymentType, Plan, SubscriptionSettings
from app.features.subscriptions.schema import CENT, PaymentConfirmation, QuoteView

QUOTE_TTL = timedelta(minutes=10)
ZERO = Decimal("0.00")


def calendar_end(start: datetime, plan: Plan) -> datetime:
    local = start.astimezone(BUSINESS_ZONE)
    months = 12 if plan == Plan.ANNUAL else 6
    year, month = divmod(local.year * 12 + local.month - 1 + months, 12)
    last = monthrange(year, month + 1)[1]
    return local.replace(year=year, month=month + 1, day=min(local.day, last), fold=0).astimezone(timezone.utc)


def trial_end(start: datetime, days: int) -> datetime:
    return (start.astimezone(BUSINESS_ZONE) + timedelta(days=days)).astimezone(timezone.utc)


def _duration(value: timedelta) -> int:
    return (value.days * 86400 + value.seconds) * 1_000_000 + value.microseconds


def payload_bytes(values: dict) -> bytes:
    return dumps(values, sort_keys=True, separators=(",", ":"), default=str).encode()


def fingerprint(values: dict) -> str:
    return sha256(payload_bytes(values)).hexdigest()


@dataclass(frozen=True)
class Price:
    view: QuoteView
    snapshot: dict


def calculate(
    prices: SubscriptionSettings, *, actor: UUID, scope: dict, plan: Plan, payment_type: PaymentType,
    count: int, starts: datetime, expires: datetime, instant: datetime, override: Decimal | None,
    future_upgrade: bool = False,
) -> Price:
    annual = plan == Plan.ANNUAL
    base = prices.annual_base_price if annual else prices.semiannual_base_price
    extra = prices.annual_extra_branch_price if annual else prices.semiannual_extra_branch_price
    custom = count > prices.auto_pricing_max_branches
    total = base + extra * (count - 1)
    snapshot = {"currency": "USD", "settings_at": prices.updated_at.isoformat(), "base_price": str(base),
                "extra_branch_price": str(extra), "auto_pricing_max_branches": prices.auto_pricing_max_branches,
                "branch_count": count, "custom_pricing_required": custom}
    remaining_days = None
    if payment_type == PaymentType.BRANCH_UPGRADE:
        duration = _duration(expires - starts)
        remaining = max(0, min(duration, _duration(expires - instant)))
        total = (extra * Decimal(remaining) / Decimal(duration)).quantize(CENT, rounding=ROUND_HALF_UP)
        snapshot.update(total_microseconds=duration, remaining_microseconds=remaining, future_period=future_upgrade)
        remaining_days = max(0, (expires.astimezone(BUSINESS_ZONE).date()
                             - max(starts, instant).astimezone(BUSINESS_ZONE).date()).days)
    original = None if custom else total
    final = original if override is None else override
    discount = max(ZERO, original - final) if original is not None and final is not None else ZERO
    snapshot.update(original_amount=None if original is None else str(original), agreed_price=None if final is None else str(final))
    unsigned = {"scope": scope, "actor": actor, "plan": plan, "payment_type": payment_type,
                "quoted_at": instant.astimezone(timezone.utc), "pricing": snapshot}
    quote = scoped_digest("loyalty/subscription-price/v1", payload_bytes(unsigned)).hex()
    return Price(QuoteView(subscription_type=plan, payment_type=payment_type, starts_at=starts, expires_at=expires,
                           branch_count=count, original_price=original, final_price=final, discount=discount,
                           custom_pricing_required=custom, quoted_at=instant, valid_until=instant + QUOTE_TTL, quote=quote,
                           future_upgrade=future_upgrade, remaining_days=remaining_days), snapshot)


def payment_instant(paid_at: datetime | date) -> datetime:
    return paid_at if isinstance(paid_at, datetime) else datetime.combine(paid_at, time.min, BUSINESS_ZONE)


def verify_payment(price: Price, payment: PaymentConfirmation, now: datetime) -> Decimal:
    if (not price.view.quoted_at <= now < price.view.valid_until
            or not compare_digest(price.view.quote, payment.quote)):
        raise SubscriptionRule("STALE_PRICE_QUOTE", "Refresh the pricing preview before confirming payment.")
    final = price.view.final_price
    if final is None:
        raise SubscriptionRule("CUSTOM_PRICE_REQUIRED", "Enter a final price before confirming payment.", status=422)
    if payment.amount != final:
        raise SubscriptionRule("PAYMENT_AMOUNT_MISMATCH", "The full agreed amount is required.", status=422)
    if payment_instant(payment.paid_at) > now:
        raise SubscriptionRule("PAYMENT_DATE_IN_FUTURE", "The payment date must be at or before confirmation.", status=422)
    return final

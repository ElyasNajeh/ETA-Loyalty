from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import exists, func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.audit.service import record
from app.features.branches.model import Branch
from app.features.merchants.model import Merchant
from app.features.subscriptions import pricing
from app.features.subscriptions.access import SubscriptionRule, valid_at
from app.features.subscriptions.model import CoveredBranch, Payment, PaymentType, Plan, Subscription, SubscriptionSettings
from app.features.subscriptions.schema import (
    MAX_MONEY, ConfirmedPurchase, FutureCoverage, NewMerchantPaid, NewMerchantPrice, PaymentConfirmation, PaymentView,
    PeriodView, PurchaseRequest, SettingsPatch, SettingsView, TrialPreview, UpgradeRequest,
)
from app.features.subscriptions.transition import mark_expired, queue_wallet
from app.features.users.model import User


async def db_now(db: AsyncSession) -> datetime:
    now = await db.scalar(select(func.clock_timestamp()))
    assert now is not None
    return now


async def get_settings(db: AsyncSession, *, lock: bool = False, write: bool = False) -> SubscriptionSettings:
    query = select(SubscriptionSettings).where(SubscriptionSettings.id == 1)
    row = await db.scalar(query.with_for_update(read=not write) if lock or write else query)
    assert row is not None
    return row


async def change_settings(db: AsyncSession, actor: UUID, patch: SettingsPatch) -> SettingsView:
    row = await get_settings(db, write=True)
    if patch.expected_updated_at is not None and row.updated_at != patch.expected_updated_at:
        raise SubscriptionRule("STALE_SUBSCRIPTION_SETTINGS", "Reload subscription settings before applying these changes.")
    old = SettingsView.model_validate(row)
    changes = patch.model_dump(exclude_unset=True, exclude={"expected_updated_at"})
    for field, value in changes.items():
        if getattr(row, field) != value:
            setattr(row, field, value)
    count = row.auto_pricing_max_branches - 1
    if any(base + count * extra > MAX_MONEY for base, extra in (
        (row.annual_base_price, row.annual_extra_branch_price), (row.semiannual_base_price, row.semiannual_extra_branch_price),
    )):
        raise SubscriptionRule("PRICE_LIMIT_EXCEEDED", "Automatic prices must fit the supported USD amount range.", status=422)
    if db.is_modified(row):
        await db.flush()
        await db.refresh(row)
        before = old.model_dump(mode="json", include=set(changes))
        after = SettingsView.model_validate(row).model_dump(mode="json", include=set(changes))
        record(db, actor_user_id=actor, merchant_id=None, branch_id=None, action="subscription.settings_updated",
               entity_type="subscription_settings", entity_id=UUID(int=1), details={"previous": before, "current": after})
    return SettingsView.model_validate(row)


async def current_period(db: AsyncSession, merchant: UUID, instant: datetime) -> Subscription | None:
    return await db.scalar(select(Subscription).where(Subscription.merchant_id == merchant, valid_at(instant)))


async def scoped_period(db: AsyncSession, merchant: UUID, period_id: UUID) -> Subscription:
    period = await db.scalar(select(Subscription).where(Subscription.id == period_id, Subscription.merchant_id == merchant))
    if period is None:
        raise HTTPException(404, "Subscription period not found.")
    return period


async def _latest_period(db: AsyncSession, merchant: UUID) -> Subscription | None:
    return await db.scalar(select(Subscription).where(Subscription.merchant_id == merchant)
                           .order_by(Subscription.starts_at.desc(), Subscription.id.desc()).limit(1))


async def purchase_type(db: AsyncSession, merchant: UUID) -> PaymentType:
    prior_paid = await db.scalar(select(exists().where(
        Subscription.merchant_id == merchant, Subscription.subscription_type != Plan.TRIAL,
    )))
    return PaymentType.RENEWAL if prior_paid else PaymentType.NEW_SUBSCRIPTION


def _audit(db: AsyncSession, actor: UUID, period: Subscription, action: str, branch: UUID | None = None, **details) -> None:
    record(db, actor_user_id=actor, merchant_id=period.merchant_id, branch_id=branch, action=f"subscription.{action}",
           entity_type="subscription", entity_id=period.id, details=details)


async def _cover(db: AsyncSession, period: Subscription, branch_ids: list[UUID]) -> None:
    await db.execute(insert(CoveredBranch), [
        {"subscription_id": period.id, "merchant_id": period.merchant_id, "branch_id": branch_id} for branch_id in branch_ids
    ])


async def _validate_branches(db: AsyncSession, merchant: UUID, branch_ids: list[UUID]) -> None:
    count = await db.scalar(select(func.count()).select_from(Branch).where(Branch.merchant_id == merchant, Branch.id.in_(branch_ids)))
    if count != len(branch_ids):
        raise HTTPException(404, "One or more branches were not found for this merchant.")


async def trial_quote(db: AsyncSession, merchant: UUID, days: int | None, branch_ids: list[UUID] | None = None,
                      *, lock: bool = False) -> tuple[TrialPreview, list[UUID], int]:
    configured = await get_settings(db, lock=lock)
    now = await db_now(db)
    latest = await _latest_period(db, merchant)
    if latest is not None and latest.expires_at > now:
        raise SubscriptionRule("SUBSCRIPTION_ALREADY_PURCHASED", "Existing or prepaid coverage prevents a new trial.")
    if branch_ids is not None:
        await _validate_branches(db, merchant, branch_ids)
        branches = branch_ids
    else:
        branches = list(await db.scalars(select(Branch.id).where(Branch.merchant_id == merchant)))
    if not branches:
        raise SubscriptionRule("BRANCH_REQUIRED", "The merchant must have at least one branch.")
    duration = days if days is not None else configured.default_trial_days
    return TrialPreview(starts_at=now, expires_at=pricing.trial_end(now, duration), branch_count=len(branches)), branches, duration


async def activate_trial(db: AsyncSession, merchant: UUID, actor: UUID, days: int | None,
                         branch_ids: list[UUID] | None = None) -> PeriodView:
    preview, branches, duration = await trial_quote(db, merchant, days, branch_ids, lock=True)
    now = preview.starts_at
    period = Subscription(merchant_id=merchant, subscription_type=Plan.TRIAL, starts_at=now,
                          expires_at=preview.expires_at, branch_count=len(branches), original_price=pricing.ZERO,
                          final_price=pricing.ZERO, pricing_snapshot={"currency": "USD", "trial_days": duration}, created_by=actor)
    db.add(period)
    await db.flush()
    await _cover(db, period, branches)
    _audit(db, actor, period, "trial_activated", days=duration, branch_count=len(branches))
    await mark_expired(db, merchant, now)
    await queue_wallet(db, merchant, status_changed=True)
    return PeriodView.model_validate(period)


async def trial_extension_quote(db: AsyncSession, merchant: UUID, days: int,
                                expected_expires_at: datetime | None = None) -> tuple[TrialPreview, Subscription]:
    now = await db_now(db)
    period = await current_period(db, merchant, now)
    if period is None or period.subscription_type != Plan.TRIAL:
        raise SubscriptionRule("NO_ACTIVE_TRIAL", "Only an active trial can be extended.")
    previous = period.expires_at
    if expected_expires_at is not None and previous != expected_expires_at:
        raise SubscriptionRule("STALE_TRIAL_PREVIEW", "The trial has changed. Preview the extension again.")
    expiry = pricing.trial_end(previous, days)
    if await db.scalar(select(exists().where(
        Subscription.merchant_id == merchant, Subscription.starts_at >= previous, Subscription.starts_at < expiry,
    ))):
        raise SubscriptionRule("PREPAID_COVERAGE_CONFLICT", "The extension would overlap existing prepaid coverage.")
    return TrialPreview(starts_at=period.starts_at, expires_at=expiry, current_expiration=previous,
                        branch_count=period.branch_count), period


async def extend_trial(db: AsyncSession, merchant: UUID, actor: UUID, days: int,
                       expected_expires_at: datetime | None = None) -> PeriodView:
    preview, period = await trial_extension_quote(db, merchant, days, expected_expires_at)
    previous = period.expires_at
    period.expires_at = preview.expires_at
    _audit(db, actor, period, "trial_extended", days=days, previous_expiry=previous.isoformat(),
           expires_at=period.expires_at.isoformat())
    await db.flush()
    return PeriodView.model_validate(period)


async def include_trial_branch(db: AsyncSession, merchant: UUID, branch: UUID, actor: UUID) -> None:
    now = await db_now(db)
    period = await current_period(db, merchant, now)
    if period is not None and period.subscription_type == Plan.TRIAL:
        period.branch_count += 1
        await db.flush()
        await _cover(db, period, [branch])
        _audit(db, actor, period, "trial_branch_covered", branch)
        await queue_wallet(db, merchant)


async def quote_new_merchant(
    db: AsyncSession, actor: UUID, request: NewMerchantPrice, *, now: datetime, quoted_at: datetime | None = None,
) -> pricing.Price:
    prices = await get_settings(db, lock=quoted_at is not None)
    plan = Plan(request.subscription_type)
    return pricing.calculate(prices, actor=actor, scope={"new_merchant": True}, plan=plan,
                             payment_type=PaymentType.NEW_SUBSCRIPTION, count=1, starts=now,
                             expires=pricing.calendar_end(now, plan), instant=quoted_at or now, override=request.agreed_price)


async def quote_purchase(
    db: AsyncSession, merchant: UUID, actor: UUID, request: PurchaseRequest, *, now: datetime, quoted_at: datetime | None = None,
) -> pricing.Price:
    await _validate_branches(db, merchant, request.branch_ids)
    latest = await _latest_period(db, merchant)
    if request.payment_type != await purchase_type(db, merchant):
        raise SubscriptionRule("WRONG_PURCHASE_TYPE", "Use renewal for a merchant with a prior paid subscription.")
    anchor = latest.expires_at if latest and latest.expires_at > now else None
    starts = anchor or now
    plan = Plan(request.subscription_type)
    scope = {"merchant": merchant, "branches": request.branch_ids, "anchor": anchor, "latest": latest.id if latest else None}
    prices = await get_settings(db, lock=quoted_at is not None)
    return pricing.calculate(prices, actor=actor, scope=scope, plan=plan, payment_type=request.payment_type,
                             count=len(request.branch_ids), starts=starts, expires=pricing.calendar_end(starts, plan),
                             instant=quoted_at or now, override=request.agreed_price)


async def quote_upgrade(
    db: AsyncSession, merchant: UUID, period_id: UUID, actor: UUID, request: UpgradeRequest, *, now: datetime,
    quoted_at: datetime | None = None,
) -> tuple[pricing.Price, Subscription]:
    await _validate_branches(db, merchant, [request.branch_id])
    period = await scoped_period(db, merchant, period_id)
    if period.subscription_type == Plan.TRIAL or period.expires_at <= now:
        raise SubscriptionRule("PAID_PERIOD_REQUIRED", "Choose a current or future paid subscription period.")
    if await db.get(CoveredBranch, (period.id, request.branch_id)) is not None:
        raise SubscriptionRule("BRANCH_ALREADY_COVERED", "The selected period already covers this branch.")
    scope = {"merchant": merchant, "period": period.id, "branch": request.branch_id}
    prices = await get_settings(db, lock=quoted_at is not None)
    price = pricing.calculate(prices, actor=actor, scope=scope, plan=period.subscription_type, payment_type=PaymentType.BRANCH_UPGRADE,
                              count=period.branch_count + 1, starts=period.starts_at, expires=period.expires_at,
                              instant=quoted_at or now, override=request.agreed_price, future_upgrade=period.starts_at > now)
    if quoted_at is None:
        linked = select(CoveredBranch.branch_id).where(
            CoveredBranch.subscription_id == Subscription.id, CoveredBranch.branch_id == request.branch_id,
        ).exists()
        rows = (await db.execute(select(Subscription.id.label("subscription_id"), Subscription.starts_at,
                                        Subscription.expires_at, linked.label("branch_covered")).where(
            Subscription.merchant_id == merchant, Subscription.id != period.id, Subscription.starts_at > now,
        ).order_by(Subscription.starts_at, Subscription.id).limit(21))).mappings().all()
        price.view.other_prepaid_periods = [FutureCoverage.model_validate(row) for row in rows[:20]]
        price.view.more_prepaid_periods = len(rows) > 20
    return price, period


async def _replay(db: AsyncSession, merchant: UUID, actor: UUID, key: UUID, fingerprint: str) -> ConfirmedPurchase | None:
    existing = await db.scalar(select(Payment).where(Payment.idempotency_key == key))
    if existing is None:
        return None
    if (existing.merchant_id, existing.recorded_by, existing.request_fingerprint) != (merchant, actor, fingerprint):
        raise SubscriptionRule("IDEMPOTENCY_KEY_REUSED", "The payment confirmation key has already been used.")
    return _confirmation(await scoped_period(db, merchant, existing.subscription_id), existing)


def _confirmation(period: Subscription, payment: Payment) -> ConfirmedPurchase:
    return ConfirmedPurchase(subscription=PeriodView.model_validate(period), payment=PaymentView.model_validate(payment))


async def _record_payment(
    db: AsyncSession, period: Subscription, actor: UUID, data: PaymentConfirmation, price: pricing.Price,
    final: Decimal, request_fingerprint: str, *, branch: UUID | None = None,
) -> ConfirmedPurchase:
    name, name_ar, name_en, recorder = (await db.execute(
        select(Merchant.name, Merchant.name_ar, Merchant.name_en, User.full_name)
        .join(User, User.id == actor).where(Merchant.id == period.merchant_id),
    )).one()
    branch_names = None
    if branch is not None:
        branch_names = dict((await db.execute(select(Branch.name, Branch.name_ar, Branch.name_en)
                            .where(Branch.id == branch, Branch.merchant_id == period.merchant_id))).mappings().one())
    snapshot = {**price.snapshot, "receipt": {
        "merchant": {"name": name, "name_ar": name_ar, "name_en": name_en},
        "recorder": recorder, "branch": branch_names, "plan": period.subscription_type.value,
        "starts_at": period.starts_at.isoformat(), "expires_at": period.expires_at.isoformat(),
    }}
    payment = Payment(merchant_id=period.merchant_id, subscription_id=period.id, branch_id=branch,
                      payment_type=price.view.payment_type, payment_method=data.method, original_amount=price.view.original_price,
                      amount=final, paid_at=pricing.payment_instant(data.paid_at).astimezone(timezone.utc), notes=data.notes, recorded_by=actor,
                      idempotency_key=data.idempotency_key, request_fingerprint=request_fingerprint, pricing_snapshot=snapshot)
    db.add(payment)
    try:
        await db.flush()
    except IntegrityError as exc:
        if getattr(exc.orig.__cause__, "constraint_name", None) == "subscription_payments_idempotency_key_key":
            raise SubscriptionRule("IDEMPOTENCY_KEY_REUSED", "The payment confirmation key has already been used.") from None
        raise
    _audit(db, actor, period, "payment_confirmed", branch, payment_id=str(payment.id), payment_type=payment.payment_type,
           original_amount=str(payment.original_amount) if payment.original_amount is not None else None,
           final_amount=str(final), manual_price=payment.original_amount != final)
    return _confirmation(period, payment)


async def _buy(
    db: AsyncSession, merchant: UUID, actor: UUID, branch_ids: list[UUID], payment: PaymentConfirmation,
    price: pricing.Price, now: datetime, request_fingerprint: str,
) -> ConfirmedPurchase:
    view = price.view
    final = pricing.verify_payment(price, payment, await db_now(db))
    period = Subscription(merchant_id=merchant, subscription_type=view.subscription_type, starts_at=view.starts_at,
                          expires_at=view.expires_at, branch_count=view.branch_count, original_price=view.original_price,
                          final_price=final, pricing_snapshot=price.snapshot, created_by=actor)
    db.add(period)
    await db.flush()
    await _cover(db, period, branch_ids)
    result = await _record_payment(db, period, actor, payment, price, final, request_fingerprint)
    _audit(db, actor, period, "renewed" if view.payment_type == PaymentType.RENEWAL else "activated", branch_count=len(branch_ids))
    if view.starts_at <= now:
        await mark_expired(db, merchant, now)
        await queue_wallet(db, merchant, status_changed=True)
    return result


async def confirm_purchase(db: AsyncSession, merchant: UUID, actor: UUID, request: PurchaseRequest, payment: PaymentConfirmation):
    request_key = pricing.fingerprint({"purchase": request.model_dump(mode="json"), "payment": payment.model_dump(mode="json")})
    replay = await _replay(db, merchant, actor, payment.idempotency_key, request_key)
    if replay is not None:
        return replay
    now = await db_now(db)
    price = await quote_purchase(db, merchant, actor, request, now=now, quoted_at=payment.quoted_at)
    return await _buy(db, merchant, actor, request.branch_ids, payment, price, now, request_key)


async def confirm_new_merchant(db: AsyncSession, merchant: UUID, branch: UUID, actor: UUID, request: NewMerchantPaid):
    now = await db_now(db)
    price = await quote_new_merchant(db, actor, request, now=now, quoted_at=request.payment.quoted_at)
    request_key = pricing.fingerprint({"new_merchant": merchant, "confirmation": request.model_dump(mode="json")})
    return await _buy(db, merchant, actor, [branch], request.payment, price, now, request_key)


async def confirm_upgrade(
    db: AsyncSession, merchant: UUID, period_id: UUID, actor: UUID, request: UpgradeRequest, payment: PaymentConfirmation,
) -> ConfirmedPurchase:
    request_key = pricing.fingerprint({"upgrade": request.model_dump(mode="json"), "period": period_id,
                                       "payment": payment.model_dump(mode="json")})
    replay = await _replay(db, merchant, actor, payment.idempotency_key, request_key)
    if replay is not None:
        return replay
    now = await db_now(db)
    price, period = await quote_upgrade(db, merchant, period_id, actor, request, now=now, quoted_at=payment.quoted_at)
    now = await db_now(db)
    if period.expires_at <= now:
        raise SubscriptionRule("PAID_PERIOD_REQUIRED", "The selected subscription has ended.")
    final = pricing.verify_payment(price, payment, now)
    period.branch_count += 1
    await db.flush()
    await _cover(db, period, [request.branch_id])
    result = await _record_payment(db, period, actor, payment, price, final, request_key, branch=request.branch_id)
    _audit(db, actor, period, "branch_upgraded", request.branch_id, branch_count=period.branch_count)
    if period.starts_at <= now:
        await queue_wallet(db, merchant)
    return result

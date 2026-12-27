from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import (
    DateTime,
    cast,
    column,
    func,
    insert,
    literal_column,
    select,
    tuple_,
)
from sqlalchemy.dialects.postgresql import TSTZRANGE
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.business_time import BUSINESS_ZONE
from app.features.audit.service import record
from app.features.branches.model import Branch
from app.features.merchants.model import Merchant
from app.features.subscriptions import pricing
from app.features.subscriptions.access import SubscriptionRule, valid_at
from app.features.subscriptions.model import (
    CoveredBranch,
    Payment,
    PaymentType,
    Plan,
    Subscription,
    SubscriptionSettings,
)
from app.features.subscriptions.schema import (
    ConfirmedPurchase,
    NewMerchantPaid,
    NewMerchantPrice,
    PaymentConfirmation,
    PaymentView,
    PeriodView,
    PurchaseRequest,
    SettingsPatch,
    SettingsView,
    TrialPreview,
)
from app.features.subscriptions.transition import mark_expired, queue_wallet
from app.features.users.model import User


async def db_now(db: AsyncSession) -> datetime:
    now = await db.scalar(select(func.clock_timestamp()))
    assert now is not None
    return now


async def get_settings(
    db: AsyncSession, *, lock: bool = False, write: bool = False
) -> SubscriptionSettings:
    query = select(SubscriptionSettings).where(SubscriptionSettings.id == 1)
    row = await db.scalar(
        query.with_for_update(read=not write) if lock or write else query
    )
    assert row is not None
    return row


async def change_settings(
    db: AsyncSession, actor: UUID, patch: SettingsPatch
) -> SettingsView:
    row = await get_settings(db, write=True)
    if (
        patch.expected_updated_at is not None
        and row.updated_at != patch.expected_updated_at
    ):
        raise SubscriptionRule(
            "STALE_SUBSCRIPTION_SETTINGS",
            "Reload subscription settings before applying these changes.",
        )
    old = SettingsView.model_validate(row)
    changes = patch.model_dump(exclude_unset=True, exclude={"expected_updated_at"})
    for field, value in changes.items():
        if getattr(row, field) != value:
            setattr(row, field, value)
    if db.is_modified(row):
        await db.flush()
        await db.refresh(row)
        before = old.model_dump(mode="json", include=set(changes))
        after = SettingsView.model_validate(row).model_dump(
            mode="json", include=set(changes)
        )
        record(
            db,
            actor_user_id=actor,
            merchant_id=None,
            branch_id=None,
            action="subscription.settings_updated",
            entity_type="subscription_settings",
            entity_id=UUID(int=1),
            details={"previous": before, "current": after},
        )
    return SettingsView.model_validate(row)


def branch_periods(merchant, branch):
    return (
        select(Subscription)
        .join(CoveredBranch, CoveredBranch.subscription_id == Subscription.id)
        .where(
            Subscription.merchant_id == merchant,
            CoveredBranch.branch_id == branch,
        )
    )


async def current_period(
    db: AsyncSession, merchant: UUID, branch: UUID, instant: datetime
) -> Subscription | None:
    return await db.scalar(branch_periods(merchant, branch).where(valid_at(instant)))


async def scoped_period(
    db: AsyncSession, merchant: UUID, period_id: UUID
) -> Subscription:
    period = await db.scalar(
        select(Subscription).where(
            Subscription.id == period_id, Subscription.merchant_id == merchant
        )
    )
    if period is None:
        raise HTTPException(404, "Subscription period not found.")
    return period


async def _latest_period(
    db: AsyncSession, merchant: UUID, branch: UUID
) -> Subscription | None:
    return await db.scalar(
        branch_periods(merchant, branch)
        .order_by(Subscription.starts_at.desc(), Subscription.id.desc())
        .limit(1)
    )


async def purchase_type(
    db: AsyncSession, merchant: UUID, branch: UUID | None = None
) -> PaymentType:
    periods = (
        branch_periods(merchant, branch)
        if branch is not None
        else select(Subscription).where(Subscription.merchant_id == merchant)
    )
    prior_paid = await db.scalar(
        select(periods.where(Subscription.subscription_type != Plan.TRIAL).exists())
    )
    return PaymentType.RENEWAL if prior_paid else PaymentType.NEW_SUBSCRIPTION


def _audit(
    db: AsyncSession,
    actor: UUID,
    period: Subscription,
    action: str,
    branch: UUID | None = None,
    **details,
) -> None:
    record(
        db,
        actor_user_id=actor,
        merchant_id=period.merchant_id,
        branch_id=branch,
        action=f"subscription.{action}",
        entity_type="subscription",
        entity_id=period.id,
        details=details,
    )


async def _cover(
    db: AsyncSession, period: Subscription, branch_ids: list[UUID]
) -> None:
    await db.execute(
        insert(CoveredBranch),
        [
            {
                "subscription_id": period.id,
                "merchant_id": period.merchant_id,
                "branch_id": branch_id,
            }
            for branch_id in branch_ids
        ],
    )


async def resolve_branch(
    db: AsyncSession, merchant: UUID, branch: UUID | None
) -> Branch:
    query = select(Branch).where(Branch.merchant_id == merchant)
    if branch is not None:
        selected = await db.scalar(query.where(Branch.id == branch))
        if selected is None:
            raise HTTPException(404, "Branch not found for this merchant.")
        return selected
    branches = (await db.scalars(query.limit(2))).all()
    if len(branches) != 1:
        raise SubscriptionRule(
            "BRANCH_REQUIRED",
            "Choose exactly one branch for this operation.",
            status=422,
        )
    return branches[0]


async def trial_available(db: AsyncSession, merchant: UUID, branch: UUID) -> bool:
    return not bool(await db.scalar(select(branch_periods(merchant, branch).exists())))


async def trial_quote(
    db: AsyncSession,
    merchant: UUID,
    days: int | None,
    branch_ids: list[UUID] | None = None,
    *,
    lock: bool = False,
) -> tuple[TrialPreview, list[UUID], int]:
    configured = await get_settings(db, lock=lock)
    now = await db_now(db)
    branch = await resolve_branch(db, merchant, branch_ids[0] if branch_ids else None)
    if not await trial_available(db, merchant, branch.id):
        raise SubscriptionRule(
            "SUBSCRIPTION_ALREADY_PURCHASED",
            "A branch with subscription history cannot receive a new trial.",
        )
    duration = days if days is not None else configured.default_trial_days
    return (
        TrialPreview(
            starts_at=now, expires_at=pricing.trial_end(now, duration), branch_count=1
        ),
        [branch.id],
        duration,
    )


async def activate_trial(
    db: AsyncSession,
    merchant: UUID,
    actor: UUID,
    days: int | None,
    branch_ids: list[UUID] | None = None,
) -> PeriodView:
    preview, branches, duration = await trial_quote(
        db, merchant, days, branch_ids, lock=True
    )
    now = preview.starts_at
    period = Subscription(
        merchant_id=merchant,
        subscription_type=Plan.TRIAL,
        starts_at=now,
        expires_at=preview.expires_at,
        branch_count=len(branches),
        original_price=pricing.ZERO,
        final_price=pricing.ZERO,
        pricing_snapshot={"currency": "USD", "trial_days": duration},
        created_by=actor,
    )
    db.add(period)
    await db.flush()
    await _cover(db, period, branches)
    _audit(
        db, actor, period, "trial_activated", branches[0], days=duration, branch_count=1
    )
    await mark_expired(db, merchant, now)
    await queue_wallet(db, merchant, status_changed=True)
    return PeriodView.model_validate(period)


async def trial_extension_quote(
    db: AsyncSession,
    merchant: UUID,
    days: int,
    expected_expires_at: datetime | None = None,
    *,
    branch_id: UUID | None = None,
) -> tuple[TrialPreview, Subscription]:
    branch = await resolve_branch(db, merchant, branch_id)
    now = await db_now(db)
    period = await current_period(db, merchant, branch.id, now)
    if period is None or period.subscription_type != Plan.TRIAL:
        raise SubscriptionRule(
            "NO_ACTIVE_TRIAL", "Only an active trial can be extended."
        )
    if period.branch_count != 1:
        raise SubscriptionRule(
            "SHARED_TRIAL_HISTORY",
            "A historical shared trial cannot be extended for an individual branch.",
        )
    previous = period.expires_at
    if expected_expires_at is not None and previous != expected_expires_at:
        raise SubscriptionRule(
            "STALE_TRIAL_PREVIEW", "The trial has changed. Preview the extension again."
        )
    expiry = pricing.trial_end(previous, days)
    if await db.scalar(
        select(
            branch_periods(merchant, branch.id)
            .where(
                Subscription.starts_at >= previous,
                Subscription.starts_at < expiry,
            )
            .exists()
        )
    ):
        raise SubscriptionRule(
            "PREPAID_COVERAGE_CONFLICT",
            "The extension would overlap existing prepaid coverage.",
        )
    return TrialPreview(
        starts_at=period.starts_at,
        expires_at=expiry,
        current_expiration=previous,
        branch_count=period.branch_count,
    ), period


async def extend_trial(
    db: AsyncSession,
    merchant: UUID,
    actor: UUID,
    days: int,
    expected_expires_at: datetime | None = None,
    *,
    branch_id: UUID | None = None,
) -> PeriodView:
    preview, period = await trial_extension_quote(
        db, merchant, days, expected_expires_at, branch_id=branch_id
    )
    previous = period.expires_at
    period.expires_at = preview.expires_at
    _audit(
        db,
        actor,
        period,
        "trial_extended",
        branch_id,
        days=days,
        previous_expiry=previous.isoformat(),
        expires_at=period.expires_at.isoformat(),
    )
    await db.flush()
    return PeriodView.model_validate(period)


async def quote_new_merchant(
    db: AsyncSession,
    actor: UUID,
    request: NewMerchantPrice,
    *,
    now: datetime,
    quoted_at: datetime | None = None,
) -> pricing.Price:
    prices = await get_settings(db, lock=quoted_at is not None)
    plan = Plan(request.subscription_type)
    return pricing.calculate(
        prices,
        actor=actor,
        scope={
            "new_merchant": True,
            "business_date": now.astimezone(BUSINESS_ZONE).date(),
        },
        plan=plan,
        payment_type=PaymentType.NEW_SUBSCRIPTION,
        branch_position=1,
        starts=now,
        expires=pricing.calendar_end(now, plan),
        instant=quoted_at or now,
        override=request.agreed_price,
    )


async def quote_purchase(
    db: AsyncSession,
    merchant: UUID,
    actor: UUID,
    request: PurchaseRequest,
    *,
    now: datetime,
    quoted_at: datetime | None = None,
) -> pricing.Price:
    branch = await resolve_branch(db, merchant, request.branch_ids[0])
    latest = await _latest_period(db, merchant, branch.id)
    if request.payment_type != await purchase_type(db, merchant, branch.id):
        raise SubscriptionRule(
            "WRONG_PURCHASE_TYPE",
            "Use renewal for a branch with a prior paid subscription.",
        )
    ranges = (
        select(
            func.range_agg(
                func.tstzrange(
                    CoveredBranch.starts_at,
                    CoveredBranch.expires_at,
                    literal_column("'[)'"),
                )
            )
        )
        .where(CoveredBranch.branch_id == branch.id, CoveredBranch.expires_at > now)
        .scalar_subquery()
    )
    spans = func.unnest(ranges).table_valued(column("span", TSTZRANGE)).render_derived()
    anchor = await db.scalar(
        select(func.upper(spans.c.span)).where(
            spans.c.span.bool_op("@>")(cast(now, DateTime(timezone=True)))
        )
    )
    starts = anchor or now
    plan = Plan(request.subscription_type)
    expires = pricing.calendar_end(starts, plan)
    if await db.scalar(
        select(
            branch_periods(merchant, branch.id)
            .where(
                Subscription.starts_at < expires,
                Subscription.expires_at > starts,
            )
            .exists()
        )
    ):
        raise SubscriptionRule(
            "PREPAID_COVERAGE_CONFLICT",
            "The chosen term overlaps an existing prepaid period.",
        )
    scope = {
        "merchant": merchant,
        "branch": branch.id,
        "anchor": anchor,
        "latest": latest.id if latest else None,
        "business_date": starts.astimezone(BUSINESS_ZONE).date(),
    }
    prices = await get_settings(db, lock=quoted_at is not None)
    position = (
        await db.scalar(
            select(func.count())
            .select_from(Branch)
            .where(
                Branch.merchant_id == merchant,
                tuple_(Branch.created_at, Branch.id)
                <= tuple_(branch.created_at, branch.id),
            )
        )
        or 1
    )
    additional_rate = False
    if position <= prices.auto_pricing_max_branches:
        paid = CoveredBranch.__table__.alias("paid_coverage")
        trial = CoveredBranch.__table__.alias("active_trial")
        trial_period = Subscription.__table__.alias("trial_period")
        follows_active_trial = (
            select(trial.c.branch_id)
            .join(
                trial_period,
                trial_period.c.id == trial.c.subscription_id,
            )
            .where(
                trial.c.merchant_id == paid.c.merchant_id,
                trial.c.branch_id == paid.c.branch_id,
                trial.c.starts_at <= now,
                trial.c.expires_at > now,
                trial.c.expires_at == paid.c.starts_at,
                trial_period.c.subscription_type == Plan.TRIAL,
            )
            .exists()
        )
        confirmed = (
            select(Payment.id)
            .where(
                Payment.merchant_id == paid.c.merchant_id,
                Payment.subscription_id == paid.c.subscription_id,
                Payment.payment_type != PaymentType.BRANCH_UPGRADE,
            )
            .exists()
        )
        other_paid_branch = (
            select(paid.c.branch_id)
            .select_from(paid)
            .join(
                Branch,
                (Branch.id == paid.c.branch_id)
                & (Branch.merchant_id == paid.c.merchant_id),
            )
            .join(Subscription, Subscription.id == paid.c.subscription_id)
            .where(
                paid.c.merchant_id == merchant,
                paid.c.branch_id != branch.id,
                Branch.is_active,
                paid.c.expires_at > now,
                Subscription.subscription_type != Plan.TRIAL,
                confirmed,
                (paid.c.starts_at <= now) | follows_active_trial,
            )
        )
        additional_rate = bool(await db.scalar(select(other_paid_branch.exists())))
    return pricing.calculate(
        prices,
        actor=actor,
        scope=scope,
        plan=plan,
        payment_type=request.payment_type,
        branch_position=position,
        starts=starts,
        expires=expires,
        instant=quoted_at or now,
        override=request.agreed_price,
        additional_rate=additional_rate,
    )


async def _replay(
    db: AsyncSession, merchant: UUID, actor: UUID, key: UUID, fingerprint: str
) -> ConfirmedPurchase | None:
    existing = await db.scalar(select(Payment).where(Payment.idempotency_key == key))
    if existing is None:
        return None
    if (existing.merchant_id, existing.recorded_by, existing.request_fingerprint) != (
        merchant,
        actor,
        fingerprint,
    ):
        raise SubscriptionRule(
            "IDEMPOTENCY_KEY_REUSED",
            "The payment confirmation key has already been used.",
        )
    return _confirmation(
        await scoped_period(db, merchant, existing.subscription_id), existing
    )


def _confirmation(period: Subscription, payment: Payment) -> ConfirmedPurchase:
    return ConfirmedPurchase(
        subscription=PeriodView.model_validate(period),
        payment=PaymentView.model_validate(payment),
    )


async def _record_payment(
    db: AsyncSession,
    period: Subscription,
    actor: UUID,
    data: PaymentConfirmation,
    price: pricing.Price,
    final: Decimal,
    request_fingerprint: str,
    *,
    branch: UUID,
    batch_id: UUID | None = None,
) -> ConfirmedPurchase:
    name, name_ar, name_en, recorder = (
        await db.execute(
            select(Merchant.name, Merchant.name_ar, Merchant.name_en, User.full_name)
            .join(User, User.id == actor)
            .where(Merchant.id == period.merchant_id),
        )
    ).one()
    branch_names = dict(
        (
            await db.execute(
                select(Branch.name, Branch.name_ar, Branch.name_en).where(
                    Branch.id == branch, Branch.merchant_id == period.merchant_id
                )
            )
        )
        .mappings()
        .one()
    )
    snapshot = {
        **price.snapshot,
        "receipt": {
            "merchant": {"name": name, "name_ar": name_ar, "name_en": name_en},
            "recorder": recorder,
            "branch": branch_names,
            "plan": period.subscription_type.value,
            "starts_at": period.starts_at.isoformat(),
            "expires_at": period.expires_at.isoformat(),
        },
    }
    payment = Payment(
        merchant_id=period.merchant_id,
        subscription_id=period.id,
        branch_id=branch,
        batch_id=batch_id,
        payment_type=price.view.payment_type,
        payment_method=data.method,
        original_amount=price.view.original_price,
        amount=final,
        paid_at=pricing.payment_instant(data.paid_at).astimezone(timezone.utc),
        notes=data.notes,
        recorded_by=actor,
        idempotency_key=data.idempotency_key,
        request_fingerprint=request_fingerprint,
        pricing_snapshot=snapshot,
    )
    db.add(payment)
    try:
        await db.flush()
    except IntegrityError as exc:
        if (
            getattr(exc.orig.__cause__, "constraint_name", None)
            == "subscription_payments_idempotency_key_key"
        ):
            raise SubscriptionRule(
                "IDEMPOTENCY_KEY_REUSED",
                "The payment confirmation key has already been used.",
            ) from None
        raise
    _audit(
        db,
        actor,
        period,
        "payment_confirmed",
        branch,
        payment_id=str(payment.id),
        payment_type=payment.payment_type,
        original_amount=str(payment.original_amount)
        if payment.original_amount is not None
        else None,
        final_amount=str(final),
        manual_price=payment.original_amount != final,
    )
    return _confirmation(period, payment)


async def record_purchase(
    db: AsyncSession,
    merchant: UUID,
    actor: UUID,
    branch: UUID,
    payment: PaymentConfirmation,
    price: pricing.Price,
    now: datetime,
    request_fingerprint: str,
    *,
    batch_id: UUID | None = None,
) -> ConfirmedPurchase:
    view = price.view
    final = pricing.verify_payment(price, payment, await db_now(db))
    period = Subscription(
        merchant_id=merchant,
        subscription_type=view.subscription_type,
        starts_at=view.starts_at,
        expires_at=view.expires_at,
        branch_count=view.branch_count,
        original_price=view.original_price,
        final_price=final,
        pricing_snapshot=price.snapshot,
        created_by=actor,
    )
    db.add(period)
    await db.flush()
    await _cover(db, period, [branch])
    result = await _record_payment(
        db,
        period,
        actor,
        payment,
        price,
        final,
        request_fingerprint,
        branch=branch,
        batch_id=batch_id,
    )
    _audit(
        db,
        actor,
        period,
        "renewed" if view.payment_type == PaymentType.RENEWAL else "activated",
        branch,
        branch_count=1,
    )
    if batch_id is None and view.starts_at <= now:
        await mark_expired(db, merchant, now)
        await queue_wallet(db, merchant, status_changed=True)
    return result


async def confirm_purchase(
    db: AsyncSession,
    merchant: UUID,
    actor: UUID,
    request: PurchaseRequest,
    payment: PaymentConfirmation,
):
    request_key = pricing.fingerprint(
        {
            "purchase": request.model_dump(mode="json"),
            "payment": payment.model_dump(mode="json"),
        }
    )
    replay = await _replay(db, merchant, actor, payment.idempotency_key, request_key)
    if replay is not None:
        return replay
    now = await db_now(db)
    price = await quote_purchase(
        db, merchant, actor, request, now=now, quoted_at=payment.quoted_at
    )
    return await record_purchase(
        db, merchant, actor, request.branch_ids[0], payment, price, now, request_key
    )


async def confirm_new_merchant(
    db: AsyncSession,
    merchant: UUID,
    branch: UUID,
    actor: UUID,
    request: NewMerchantPaid,
):
    now = await db_now(db)
    price = await quote_new_merchant(
        db, actor, request, now=now, quoted_at=request.payment.quoted_at
    )
    request_key = pricing.fingerprint(
        {"new_merchant": merchant, "confirmation": request.model_dump(mode="json")}
    )
    return await record_purchase(
        db, merchant, actor, branch, request.payment, price, now, request_key
    )

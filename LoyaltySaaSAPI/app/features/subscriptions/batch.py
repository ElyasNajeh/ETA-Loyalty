from datetime import datetime
from uuid import UUID, uuid5

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.audit.service import record
from app.features.subscriptions import pricing, service
from app.features.subscriptions.access import SubscriptionRule
from app.features.subscriptions.model import (
    Payment,
    PaymentBatch,
    Plan,
    Subscription,
    SubscriptionStatus,
)
from app.features.subscriptions.schema import (
    BatchBranch,
    BatchLine,
    BatchPreview,
    BatchRequest,
    BranchCoverage,
    ConfirmBatch,
    ConfirmedBatch,
    ConfirmedPurchase,
    PaymentConfirmation,
    PaymentView,
    PeriodView,
    PurchaseRequest,
)
from app.features.subscriptions.transition import mark_expired, queue_wallet


async def _quote(
    db: AsyncSession,
    merchant: UUID,
    actor: UUID,
    branch: BatchBranch,
    now: datetime,
    quoted_at: datetime | None = None,
) -> pricing.Price:
    request = PurchaseRequest(
        branch_ids=[branch.branch_id],
        subscription_type=branch.subscription_type,
        agreed_price=branch.agreed_price,
        payment_type=await service.purchase_type(db, merchant, branch.branch_id),
    )
    return await service.quote_purchase(
        db, merchant, actor, request, now=now, quoted_at=quoted_at
    )


async def preview(
    db: AsyncSession, merchant: UUID, actor: UUID, data: BatchRequest
) -> BatchPreview:
    await service.get_settings(db, lock=True)
    now = await service.db_now(db)
    rows = []
    for item in data.branches:
        branch = await service.resolve_branch(db, merchant, item.branch_id)
        periods = service.branch_periods(merchant, branch.id)
        current = await db.scalar(
            periods.where(Subscription.starts_at <= now)
            .order_by(Subscription.starts_at.desc())
            .limit(1)
        )
        if current is None:
            state = SubscriptionStatus.INACTIVE
        elif current.expires_at <= now:
            state = SubscriptionStatus.EXPIRED
        else:
            state = (
                SubscriptionStatus.TRIAL
                if current.subscription_type == Plan.TRIAL
                else SubscriptionStatus.ACTIVE
            )
        quote = None
        issue = None
        try:
            quote = (await _quote(db, merchant, actor, item, now)).view
        except SubscriptionRule as error:
            if error.detail["code"] != "PREPAID_COVERAGE_CONFLICT":
                raise
            issue = "PREPAID_COVERAGE_CONFLICT"
        rows.append(
            BatchLine(
                branch=BranchCoverage.model_validate(branch, from_attributes=True),
                status=state,
                current_expiration=current.expires_at if current else None,
                quote=quote,
                issue=issue,
            )
        )
    amounts = [
        row.quote.final_price
        for row in rows
        if row.quote is not None and row.quote.final_price is not None
    ]
    total = sum(amounts, pricing.ZERO) if len(amounts) == len(rows) else None
    return BatchPreview(branches=rows, total=total)


async def get_result(db: AsyncSession, batch: PaymentBatch) -> ConfirmedBatch:
    rows = await db.execute(
        select(Subscription, Payment)
        .join(Payment, Payment.subscription_id == Subscription.id)
        .where(
            Payment.merchant_id == batch.merchant_id,
            Payment.batch_id == batch.id,
        )
        .order_by(Payment.branch_id)
    )
    allocations = [
        ConfirmedPurchase(
            subscription=PeriodView.model_validate(period),
            payment=PaymentView.model_validate(payment),
        )
        for period, payment in rows
    ]
    return ConfirmedBatch(
        id=batch.id,
        merchant_id=batch.merchant_id,
        allocations=allocations,
        total=sum((item.payment.amount for item in allocations), pricing.ZERO),
    )


async def confirm(
    db: AsyncSession, merchant: UUID, actor: UUID, data: ConfirmBatch
) -> ConfirmedBatch:
    request_key = pricing.fingerprint(data.model_dump(mode="json"))
    key = data.idempotency_key
    created = await db.scalar(
        insert(PaymentBatch)
        .values(
            id=key,
            merchant_id=merchant,
            recorded_by=actor,
            request_fingerprint=request_key,
        )
        .on_conflict_do_nothing(index_elements=[PaymentBatch.id])
        .returning(PaymentBatch.id)
    )
    batch = await db.get(PaymentBatch, key)
    assert batch is not None
    if created is None:
        if (batch.merchant_id, batch.recorded_by, batch.request_fingerprint) != (
            merchant,
            actor,
            request_key,
        ):
            raise SubscriptionRule(
                "IDEMPOTENCY_KEY_REUSED",
                "The payment confirmation key has already been used.",
            )
        return await get_result(db, batch)
    now = await service.db_now(db)
    checked = []
    total = pricing.ZERO
    for item in data.branches:
        price = await _quote(db, merchant, actor, item, now, quoted_at=item.quoted_at)
        payment = PaymentConfirmation(
            idempotency_key=uuid5(key, item.branch_id.hex),
            quote=item.quote,
            quoted_at=item.quoted_at,
            amount=item.amount,
            method=data.method,
            paid_at=data.paid_at,
            notes=data.notes,
        )
        total += pricing.verify_payment(price, payment, now)
        checked.append((item.branch_id, payment, price))
    if total != data.total:
        raise SubscriptionRule(
            "PAYMENT_AMOUNT_MISMATCH", "The full agreed amount is required.", status=422
        )
    allocations = [
        await service.record_purchase(
            db, merchant, actor, branch, payment, price, now, request_key, batch_id=key
        )
        for branch, payment, price in checked
    ]
    if any(price.view.starts_at <= now for _, _, price in checked):
        await mark_expired(db, merchant, now)
        await queue_wallet(db, merchant, status_changed=True)
    record(
        db,
        actor_user_id=actor,
        merchant_id=merchant,
        branch_id=None,
        action="subscription.batch_confirmed",
        entity_type="subscription_payment_batch",
        entity_id=key,
        details={
            "branch_count": len(allocations),
            "amount": str(total),
            "currency": "USD",
        },
    )
    return ConfirmedBatch(
        id=key, merchant_id=merchant, total=total, allocations=allocations
    )

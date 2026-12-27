from datetime import datetime
from decimal import Decimal

from sqlalchemy import String, case, cast, func, literal, null, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.business_time import BUSINESS_ZONE
from app.features.analytics import metrics as m
from app.features.analytics.period import Period
from app.features.analytics.schema import (
    ChartPoint,
    DashboardBusinessType,
    DashboardCoverage,
    DashboardFinance,
    DashboardMerchantActivity,
    DashboardPayment,
    DashboardRegistration,
    DashboardUsage,
)
from app.features.branches.model import Branch
from app.features.customers.model import Customer
from app.features.loyalty.model import TransactionType
from app.features.merchants.model import Merchant
from app.features.subscriptions.model import (
    Payment,
    PaymentMethod,
    PaymentType,
    Plan,
    Subscription,
    SubscriptionStatus,
)
from app.features.subscriptions.reporting import branch_states
from app.features.subscriptions.schema import (
    BranchSubscriptionFilters,
    BranchSubscriptionRow,
)


async def finance(db: AsyncSession, period: Period) -> DashboardFinance:
    supplied, previous = m.period_predicates(Payment.paid_at, period)
    positive = Payment.amount > 0
    collected, earlier = (
        await db.execute(
            select(
                func.coalesce(func.sum(Payment.amount).filter(supplied), 0),
                func.coalesce(func.sum(Payment.amount).filter(previous), 0),
            ).where(positive, *period.scan(Payment.paid_at))
        )
    ).one()
    plan = case(
        (
            Subscription.subscription_type.in_((Plan.ANNUAL, Plan.SEMI_ANNUAL)),
            cast(Subscription.subscription_type, String),
        ),
        else_=literal("LEGACY_UNALLOCATED"),
    )
    by_plan = dict.fromkeys(
        (Plan.ANNUAL.value, Plan.SEMI_ANNUAL.value, "LEGACY_UNALLOCATED"), Decimal(0)
    )
    by_method = dict.fromkeys(PaymentMethod, Decimal(0))
    operations = dict.fromkeys(PaymentType, 0)
    for key, method, operation, amount, count in await db.execute(
        select(
            plan,
            Payment.payment_method,
            Payment.payment_type,
            func.sum(Payment.amount),
            func.count(),
        )
        .outerjoin(
            Subscription,
            (Subscription.id == Payment.subscription_id)
            & (Subscription.merchant_id == Payment.merchant_id),
        )
        .where(supplied, positive)
        .group_by(plan, Payment.payment_method, Payment.payment_type)
    ):
        by_plan[key] += amount
        by_method[method] += amount
        operations[operation] += count

    # A batch has independent allocations in the ledger. Sum their amounts, then count one receipt per batch.
    receipt_id = func.coalesce(Payment.batch_id, Payment.id)
    is_batch = Payment.batch_id.is_not(None)
    receipts = (
        select(
            receipt_id.label("id"),
            is_batch.label("batch"),
            Payment.paid_at,
            Payment.merchant_id,
            Payment.payment_method,
            func.sum(Payment.amount).label("amount"),
            func.max(Payment.created_at).label("recorded_at"),
        )
        .where(supplied, positive)
        .group_by(
            receipt_id,
            is_batch,
            Payment.paid_at,
            Payment.merchant_id,
            Payment.payment_method,
        )
        .subquery()
    )
    count = await db.scalar(select(func.count()).select_from(receipts)) or 0
    recent = (
        await db.execute(
            select(receipts, Merchant.name, Merchant.name_ar, Merchant.name_en)
            .join(Merchant, Merchant.id == receipts.c.merchant_id)
            .order_by(
                receipts.c.paid_at.desc(),
                receipts.c.recorded_at.desc(),
                receipts.c.id.desc(),
            )
            .limit(6)
        )
    ).mappings()
    tick = m.bucket(Payment.paid_at, period)
    revenue = await db.execute(
        select(tick, func.sum(Payment.amount))
        .where(supplied, positive)
        .group_by(tick)
        .order_by(tick.desc())
        .limit(m.CHART_SIZE + 1)
    )
    charts = [
        m.series(
            period,
            "subscription_revenue",
            [
                ChartPoint(bucket=at, value=amount, currency="USD")
                for at, amount in revenue
            ],
        )
    ]
    for kind, key in (
        (PaymentType.NEW_SUBSCRIPTION, "paid_activations"),
        (PaymentType.RENEWAL, "renewals"),
    ):
        charts.append(
            await m.count_chart(
                db,
                select(Payment.id).where(
                    supplied, positive, Payment.payment_type == kind
                ),
                Payment.paid_at,
                period,
                key,
            )
        )
    return DashboardFinance(
        period=period,
        revenue=m.change(collected, earlier),
        payment_count=count,
        average_payment=m.ratio(collected, count),
        by_plan=by_plan,
        by_method=by_method,
        paid_activations=operations[PaymentType.NEW_SUBSCRIPTION],
        renewals=operations[PaymentType.RENEWAL],
        charts=charts,
        recent=[DashboardPayment.model_validate(row) for row in recent],
    )


async def coverage(db: AsyncSession, now: datetime) -> DashboardCoverage:
    branches = branch_states(BranchSubscriptionFilters(), now)
    states = branches.c
    operational = states.is_active & states.merchant_active
    trial_end_in_days = (
        func.date(func.timezone(BUSINESS_ZONE.key, states.expires_at))
        - now.astimezone(BUSINESS_ZONE).date()
    )
    trial_ending = (states.status == SubscriptionStatus.TRIAL) & (
        trial_end_in_days <= 30
    )
    ending = (states.coverage_ends_at > now) & (states.remaining_days <= 30)
    thresholds = (1, 3, 7, 14, 30)
    row = (
        await db.execute(
            select(
                *(
                    func.count().filter(states.status == kind)
                    for kind in SubscriptionStatus
                ),
                *(
                    func.count().filter(
                        states.status.in_(
                            (SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIAL)
                        ),
                        states.subscription_type == plan,
                    )
                    for plan in Plan
                ),
                func.count().filter(~states.is_active),
                func.count().filter(states.prepaid_starts_at.is_not(None)),
                func.count().filter(operational, trial_ending),
                *(
                    func.count().filter(
                        operational, ending, states.remaining_days <= days
                    )
                    for days in thresholds
                ),
            )
        )
    ).one()
    offset = len(SubscriptionStatus) + len(Plan)
    expired = states.status == SubscriptionStatus.EXPIRED
    attention = (
        await db.execute(
            select(branches)
            .where(operational, expired | ending)
            .order_by(expired.desc(), states.coverage_ends_at, states.branch_id)
            .limit(8)
        )
    ).mappings()
    return DashboardCoverage(
        as_of=now,
        statuses=dict(
            zip(SubscriptionStatus, row[: len(SubscriptionStatus)], strict=True)
        ),
        plans=dict(zip(Plan, row[len(SubscriptionStatus) : offset], strict=True)),
        disabled_branches=row[offset],
        prepaid_branches=row[offset + 1],
        trial_endings=row[offset + 2],
        upcoming=dict(zip(thresholds, row[offset + 3 :], strict=True)),
        attention=[BranchSubscriptionRow.model_validate(item) for item in attention],
    )


async def usage(db: AsyncSession, period: Period) -> DashboardUsage:
    chart_models = (
        (Merchant, "new_merchants"),
        (Branch, "new_branches"),
        (Customer, "new_customer_records"),
    )
    charts = [
        await m.count_chart(
            db,
            select(model.id).where(*period.current.contains(model.created_at)),
            model.created_at,
            period,
            key,
        )
        for model, key in chart_models
    ]
    charts.extend(await m.activity_chart(db, m.Scope(), period))
    points = int(
        await db.scalar(select(func.coalesce(func.sum(Customer.points_balance), 0)))
        or 0
    )
    tx = m.ledger(
        m.Scope(),
        period,
        effective_kinds=(TransactionType.EARN, TransactionType.REDEEM),
    ).c
    customers = func.count(func.distinct(tx.customer_id)).label("customers")
    ranked = (
        select(
            tx.merchant_id,
            customers,
            func.count()
            .filter(tx.transaction_type == TransactionType.EARN)
            .label("effective_visits"),
        )
        .group_by(tx.merchant_id)
        .order_by(customers.desc(), tx.merchant_id)
        .limit(6)
        .subquery()
    )
    usage_rows = (
        await db.execute(
            select(ranked, Merchant.name, Merchant.name_ar, Merchant.name_en)
            .join(Merchant, Merchant.id == ranked.c.merchant_id)
            .order_by(ranked.c.customers.desc(), ranked.c.merchant_id)
        )
    ).mappings()
    types = (
        await db.execute(
            select(
                Merchant.business_type.label("name"),
                Merchant.business_type_ar.label("name_ar"),
                Merchant.business_type_en.label("name_en"),
                func.count().label("count"),
            )
            .group_by(
                Merchant.business_type,
                Merchant.business_type_ar,
                Merchant.business_type_en,
            )
            .order_by(
                func.count().desc(),
                Merchant.business_type,
                Merchant.business_type_ar,
                Merchant.business_type_en,
            )
            .limit(8)
        )
    ).mappings()
    merchant_recent = (
        select(
            Merchant.id.label("merchant_id"),
            cast(null(), Branch.id.type).label("branch_id"),
            Merchant.name,
            Merchant.name_ar,
            Merchant.name_en,
            Merchant.created_at.label("at"),
        )
        .where(*period.current.contains(Merchant.created_at))
        .order_by(Merchant.created_at.desc(), Merchant.id)
        .limit(6)
    )
    branch_recent = (
        select(
            Branch.merchant_id,
            Branch.id.label("branch_id"),
            Branch.name,
            Branch.name_ar,
            Branch.name_en,
            Branch.created_at.label("at"),
        )
        .where(*period.current.contains(Branch.created_at))
        .order_by(Branch.created_at.desc(), Branch.id)
        .limit(6)
    )
    combined = union_all(merchant_recent, branch_recent).subquery()
    registrations = (
        await db.execute(
            select(combined)
            .order_by(
                combined.c.at.desc(), combined.c.merchant_id, combined.c.branch_id
            )
            .limit(6)
        )
    ).mappings()
    return DashboardUsage(
        period=period,
        charts=charts,
        current_points=points,
        business_types=[DashboardBusinessType.model_validate(item) for item in types],
        merchant_activity=[
            DashboardMerchantActivity.model_validate(item) for item in usage_rows
        ],
        recent_registrations=[
            DashboardRegistration.model_validate(item) for item in registrations
        ],
    )

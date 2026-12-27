from sqlalchemy import Numeric, String, cast, func, literal, null, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.features.analytics import metrics as m
from app.features.analytics.merchant import order
from app.features.analytics.period import Period
from app.features.analytics.schema import (
    AdminFilters,
    AdminMerchantFilters,
    AdminMerchants,
    AdminOverview,
    ChartPoint,
    MerchantRow,
    RecentActivity,
    RevenueBreakdown,
)
from app.features.branches.model import Branch
from app.features.customers.model import Customer
from app.features.merchants.model import Merchant
from app.features.subscriptions.model import (
    CoveredBranch,
    Payment,
    PaymentMethod,
    PaymentType,
    Plan,
    Subscription,
    SubscriptionStatus,
)
from app.features.subscriptions.reporting import merchant_states, valid_discount
from app.shared.bilingual import translated_sort
from app.shared.pagination import paginate


def scoped_states(filters: AdminFilters, period: Period):
    states = merchant_states(period.as_of, merchant_id=filters.merchant_id)
    if filters.subscription_status is not None:
        return (
            select(states)
            .where(states.c.status == filters.subscription_status.value)
            .subquery()
        )
    return states


def tenant_filter(column, filters: AdminFilters, states):
    if filters.subscription_status is not None:
        return (column.in_(select(states.c.merchant_id)),)
    return (column == filters.merchant_id,) if filters.merchant_id is not None else ()


async def overview(
    db: AsyncSession, filters: AdminFilters, period: Period
) -> AdminOverview:
    states = scoped_states(filters, period)
    s = states.c
    active_at = s.status == SubscriptionStatus.ACTIVE.value
    current, previous = m.period_predicates(s.created_at, period)
    statuses = dict.fromkeys(SubscriptionStatus, 0)
    annual = semiannual = expiring = activated = created = prior = 0
    for (
        state,
        size,
        active,
        prev,
        now,
        annual_count,
        six_month_count,
        expiry,
    ) in await db.execute(
        select(
            s.status,
            func.count(),
            func.count().filter(s.is_active),
            func.count().filter(previous),
            func.count().filter(current),
            func.count().filter(active_at, s.subscription_type == Plan.ANNUAL),
            func.count().filter(active_at, s.subscription_type == Plan.SEMI_ANNUAL),
            func.count().filter(
                s.remaining_days <= 30, s.coverage_ends_at > period.as_of
            ),
        ).group_by(s.status)
    ):
        statuses[SubscriptionStatus(state)] = size
        activated += active
        prior += prev
        created += now
        annual += annual_count
        semiannual += six_month_count
        expiring += expiry
    branch_total, branch_active = (
        await db.execute(
            select(func.count(), func.count().filter(Branch.is_active))
            .where(*tenant_filter(Branch.merchant_id, filters, states))
            .select_from(Branch)
        )
    ).one()
    current_customers, previous_customers = m.period_predicates(
        Customer.created_at, period
    )
    customers, new_customers, old_customers = (
        await db.execute(
            select(
                func.count(),
                func.count().filter(current_customers),
                func.count().filter(previous_customers),
            )
            .select_from(Customer)
            .where(
                *tenant_filter(Customer.merchant_id, filters, states),
                Customer.created_at < period.as_of,
            )
        )
    ).one()
    current_payment, previous_payment = m.period_predicates(Payment.paid_at, period)
    revenue, previous_revenue = (
        await db.execute(
            select(
                func.coalesce(func.sum(Payment.amount).filter(current_payment), 0),
                func.coalesce(func.sum(Payment.amount).filter(previous_payment), 0),
            ).where(
                *tenant_filter(Payment.merchant_id, filters, states),
                *period.scan(Payment.paid_at),
            )
        )
    ).one()
    merchants = sum(statuses.values())
    activity = await m.activity_totals(
        db,
        m.Scope(filters.merchant_id),
        period,
        merchants=select(s.merchant_id)
        if filters.subscription_status is not None
        else None,
    )
    return AdminOverview(
        period=period,
        merchant_id=filters.merchant_id,
        merchants=merchants,
        active_merchants=activated,
        inactive_merchants=merchants - activated,
        new_merchants=m.change(created, prior if period.previous else None),
        branches=branch_total,
        active_branches=branch_active,
        inactive_branches=branch_total - branch_active,
        customer_records=customers,
        new_customer_records=m.change(
            new_customers, old_customers if period.previous else None
        ),
        statuses=statuses,
        annual=annual,
        semiannual=semiannual,
        expiring_within_30_days=expiring,
        activity=activity,
        revenue=m.change(revenue, previous_revenue if period.previous else None),
    )


async def _revenue(
    db: AsyncSession, filters: AdminFilters, period: Period, states
) -> RevenueBreakdown:
    selected, previous = m.period_predicates(Payment.paid_at, period)
    payment_scope = tenant_filter(Payment.merchant_id, filters, states)
    gross, current, prior, discount, payers = (
        await db.execute(
            select(
                func.coalesce(func.sum(Payment.amount), 0),
                func.coalesce(func.sum(Payment.amount).filter(selected), 0),
                func.coalesce(func.sum(Payment.amount).filter(previous), 0),
                func.coalesce(
                    func.sum(
                        valid_discount(Payment.original_amount, Payment.amount)
                    ).filter(selected),
                    0,
                ),
                func.count(func.distinct(Payment.merchant_id)).filter(selected),
            ).where(*payment_scope, Payment.paid_at < period.as_of)
        )
    ).one()
    by_type, by_method = (
        dict.fromkeys(PaymentType, m.ZERO),
        dict.fromkeys(PaymentMethod, m.ZERO),
    )
    for kind, method, amount in await db.execute(
        select(Payment.payment_type, Payment.payment_method, func.sum(Payment.amount))
        .where(*payment_scope, selected)
        .group_by(Payment.payment_type, Payment.payment_method)
    ):
        by_type[kind] += amount
        by_method[method] += amount
    following = aliased(Subscription)
    next_branch = aliased(CoveredBranch)
    same_branch = (
        select(CoveredBranch.branch_id)
        .join(next_branch, next_branch.branch_id == CoveredBranch.branch_id)
        .where(
            CoveredBranch.subscription_id == Subscription.id,
            next_branch.subscription_id == following.id,
        )
        .correlate(Subscription, following)
        .exists()
    )
    contiguous = (
        select(following.id)
        .where(
            following.merchant_id == Subscription.merchant_id,
            following.starts_at == Subscription.expires_at,
            following.subscription_type != Plan.TRIAL,
            same_branch,
        )
        .exists()
    )
    eligible, renewed = (
        await db.execute(
            select(func.count(), func.count().filter(contiguous))
            .select_from(Subscription)
            .where(
                *tenant_filter(Subscription.merchant_id, filters, states),
                Subscription.subscription_type != Plan.TRIAL,
                *period.current.contains(Subscription.expires_at),
            )
        )
    ).one()
    return RevenueBreakdown(
        all_time=gross,
        selected=m.change(current, prior if period.previous else None),
        by_type=by_type,
        by_method=by_method,
        discounts=discount,
        paying_merchants=payers,
        average_per_paying_merchant=m.ratio(current, payers),
        eligible_expirations=eligible,
        contiguous_renewals=renewed,
        on_time_renewal_rate=m.ratio(renewed, eligible, percent=True),
    )


async def merchants(
    db: AsyncSession, filters: AdminMerchantFilters, period: Period
) -> AdminMerchants:
    states = scoped_states(filters, period)
    column = (
        translated_sort(states.c, "name", filters.sort_language)
        if filters.sort_by == "name"
        else states.c[filters.sort_by]
    )
    page = await paginate(
        db,
        select(states).order_by(
            *order(column, states.c.merchant_id, filters.direction)
        ),
        MerchantRow,
        page=filters.page,
        page_size=filters.page_size,
        use_mappings=True,
    )
    charts = [
        await m.count_chart(
            db,
            select(states).where(*period.current.contains(states.c.created_at)),
            states.c.created_at,
            period,
            "new_merchants",
        ),
        await m.count_chart(
            db,
            select(Customer.id).where(
                *tenant_filter(Customer.merchant_id, filters, states),
                *period.current.contains(Customer.created_at),
            ),
            Customer.created_at,
            period,
            "new_customer_records",
        ),
        await m.count_chart(
            db,
            select(Subscription.id).where(
                *tenant_filter(Subscription.merchant_id, filters, states),
                *period.current.contains(Subscription.starts_at),
                Subscription.subscription_type != Plan.TRIAL,
            ),
            Subscription.starts_at,
            period,
            "new_paid_periods",
        ),
    ]
    tick = m.bucket(Payment.paid_at, period)
    revenue = await db.execute(
        select(tick, func.sum(Payment.amount))
        .where(
            *tenant_filter(Payment.merchant_id, filters, states),
            *period.current.contains(Payment.paid_at),
        )
        .group_by(tick)
        .order_by(tick.desc())
        .limit(m.CHART_SIZE + 1)
    )
    charts.append(
        m.series(
            period,
            "subscription_revenue",
            [
                ChartPoint(bucket=at, value=amount, currency="USD")
                for at, amount in revenue
            ],
        )
    )
    return AdminMerchants(
        period=period,
        merchant_id=filters.merchant_id,
        merchants=page,
        financial=await _revenue(db, filters, period, states),
        charts=charts,
    )


async def recent(
    db: AsyncSession, filters: AdminFilters, period: Period, limit: int
) -> list[RecentActivity]:
    states = scoped_states(filters, period)
    sources = (
        select(
            Merchant.id,
            Merchant.created_at.label("at"),
            literal("MERCHANT").label("kind"),
            Merchant.name,
            Merchant.name_ar,
            Merchant.name_en,
            cast(null(), Numeric).label("amount"),
            cast(null(), String).label("currency"),
        )
        .where(
            *tenant_filter(Merchant.id, filters, states),
            *period.current.contains(Merchant.created_at),
        )
        .order_by(Merchant.created_at.desc(), Merchant.id.desc())
        .limit(limit),
        select(
            Subscription.id,
            Subscription.created_at.label("at"),
            literal("SUBSCRIPTION").label("kind"),
            Merchant.name,
            Merchant.name_ar,
            Merchant.name_en,
            cast(null(), Numeric).label("amount"),
            cast(null(), String).label("currency"),
        )
        .join(Merchant, Merchant.id == Subscription.merchant_id)
        .where(
            *tenant_filter(Subscription.merchant_id, filters, states),
            *period.current.contains(Subscription.created_at),
        )
        .order_by(Subscription.created_at.desc(), Subscription.id.desc())
        .limit(limit),
        select(
            Payment.id,
            Payment.paid_at.label("at"),
            cast(Payment.payment_type, String).label("kind"),
            Merchant.name,
            Merchant.name_ar,
            Merchant.name_en,
            Payment.amount,
            literal("USD").label("currency"),
        )
        .join(Merchant, Merchant.id == Payment.merchant_id)
        .where(
            *tenant_filter(Payment.merchant_id, filters, states),
            *period.current.contains(Payment.paid_at),
        )
        .order_by(Payment.paid_at.desc(), Payment.id.desc())
        .limit(limit),
    )
    combined = union_all(*sources).subquery()
    rows = (
        await db.execute(
            select(combined)
            .order_by(combined.c.at.desc(), combined.c.id.desc())
            .limit(limit)
        )
    ).mappings()
    return [RecentActivity.model_validate(row) for row in rows]

from datetime import datetime, time, timedelta

from fastapi import HTTPException
from sqlalchemy import (
    Numeric,
    String,
    case,
    cast,
    func,
    literal,
    null,
    or_,
    select,
    true,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.business_time import BUSINESS_ZONE
from app.features.analytics import metrics as m
from app.features.analytics.period import Interval, Period
from app.features.analytics.schema import (
    Behavior,
    BranchFilters,
    CustomerFilters,
    CustomerRow,
    CustomersReport,
    LoyaltyFilters,
    LoyaltyReport,
    MerchantDashboard,
    MerchantDashboardBranch,
    MerchantDashboardTransaction,
    MerchantOverview,
    PerformanceFilters,
    PerformanceReport,
    PerformanceRow,
    RecentActivity,
    RegistrationRow,
    RewardRank,
    SubscriptionSummary,
)
from app.features.audit.model import AuditLog
from app.features.branches.model import Branch
from app.features.customers.model import Customer
from app.features.loyalty.model import (
    CustomerBranchBalance,
    LoyaltyTransaction,
    TransactionType,
)
from app.features.rewards.model import Reward
from app.features.subscriptions.model import SubscriptionStatus
from app.features.subscriptions.reporting import (
    branch_states,
    detail as subscription_details,
)
from app.features.subscriptions.schema import BranchSubscriptionFilters
from app.features.users.model import EMPLOYEE_ROLE, User
from app.shared.pagination import PaginatedResponse, paginate


def registrations(scope: m.Scope):
    query = select(Customer.id).where(Customer.merchant_id == scope.merchant)
    if scope.branch is not None:
        query = query.where(Customer.registration_branch_id == scope.branch)
    return query


def credited_registrations(scope: m.Scope, period: Period):
    query = (
        registrations(scope)
        .join(
            AuditLog,
            (AuditLog.entity_id == Customer.id)
            & (AuditLog.merchant_id == Customer.merchant_id),
        )
        .where(
            AuditLog.entity_type == "customer",
            AuditLog.action == "customer.created",
            AuditLog.actor_user_id.is_not(None),
            *period.scan(Customer.created_at),
        )
    )
    if scope.employee is not None:
        query = query.where(AuditLog.actor_user_id == scope.employee)
    return query


def order(column, identity, direction: str):
    primary = column.asc() if direction == "asc" else column.desc()
    return primary.nulls_last(), identity.asc()


async def customer_counts(db: AsyncSession, scope: m.Scope, period: Period):
    current, previous = m.period_predicates(Customer.created_at, period)
    total, added, prior = (
        await db.execute(
            registrations(scope)
            .with_only_columns(
                func.count(),
                func.count().filter(current),
                func.count().filter(previous),
                maintain_column_froms=True,
            )
            .where(Customer.created_at < period.as_of)
        )
    ).one()
    return total, m.change(added, prior if period.previous else None)


async def overview(
    db: AsyncSession, scope: m.Scope, period: Period
) -> MerchantOverview:
    total, new = await customer_counts(db, scope, period)
    status = await subscription_details(
        db, scope.merchant, period.as_of, include_branches=False
    )
    return MerchantOverview(
        period=period,
        merchant_id=scope.merchant,
        branch_id=scope.branch,
        total_customers=total,
        new_customers=new,
        activity=await m.activity_totals(db, scope, period),
        purchases=await m.purchase_totals(db, scope, period),
        subscription=SubscriptionSummary(
            status=status.status,
            remaining_days=status.remaining_days,
            coverage_ends_at=status.coverage_ends_at,
        ),
    )


async def dashboard(
    db: AsyncSession, scope: m.Scope, period: Period
) -> MerchantDashboard:
    total, new = await customer_counts(db, scope, period)
    transactions = m.ledger(scope, period)
    tx = transactions.c
    earned, redeemed, transaction_count, unit = (
        await db.execute(
            select(
                func.coalesce(
                    func.sum(tx.points_delta).filter(
                        m.eligible(tx, TransactionType.EARN)
                    ),
                    0,
                ),
                func.coalesce(
                    -func.sum(tx.points_delta).filter(
                        m.eligible(tx, TransactionType.REDEEM)
                    ),
                    0,
                ),
                func.count(),
                m.report_unit(scope).label("program_type"),
            ).select_from(transactions)
        )
    ).one()
    ledger = LoyaltyTransaction.__table__
    recent = (
        await db.execute(
            select(
                ledger.c.id,
                Customer.full_name.label("customer_name"),
                Branch.name.label("branch_name"),
                Branch.name_ar.label("branch_name_ar"),
                Branch.name_en.label("branch_name_en"),
                ledger.c.transaction_type,
                ledger.c.points_delta,
                ledger.c.program_type,
                ledger.c.purchase_amount,
                ledger.c.currency,
                ledger.c.created_at,
            )
            .select_from(ledger)
            .join(
                Customer,
                (Customer.id == ledger.c.customer_id)
                & (Customer.merchant_id == ledger.c.merchant_id),
            )
            .join(
                Branch,
                (Branch.id == ledger.c.branch_id)
                & (Branch.merchant_id == ledger.c.merchant_id),
            )
            .where(
                *scope.transactions(ledger.c),
                *period.current.contains(ledger.c.created_at),
            )
            .order_by(ledger.c.created_at.desc(), ledger.c.id.desc())
            .limit(8)
        )
    ).mappings()
    coverage = branch_states(
        BranchSubscriptionFilters(merchant_id=scope.merchant),
        period.as_of,
        branch_id=scope.branch,
    )
    states = coverage.c
    alerts = (
        select(coverage)
        .order_by(
            states.is_active.desc(),
            states.coverage_ends_at.asc().nulls_first(),
            states.branch_id,
        )
        .limit(8)
    )
    if scope.branch is None:
        alerts = alerts.where(
            states.is_active,
            or_(
                states.status.in_(
                    (SubscriptionStatus.EXPIRED, SubscriptionStatus.INACTIVE)
                ),
                states.remaining_days <= 30,
            ),
        )
    rows = (await db.execute(alerts)).mappings()
    active_branches = await db.scalar(
        select(func.count())
        .select_from(Branch)
        .where(
            Branch.merchant_id == scope.merchant,
            Branch.is_active,
            Branch.id == scope.branch if scope.branch else literal(True),
        )
    )
    charts = await m.activity_chart(db, scope, period)
    return MerchantDashboard(
        program_type=unit,
        period=period,
        total_customers=total,
        new_customers=int(new.current),
        earned_points=int(earned),
        redeemed_points=int(redeemed),
        total_transactions=transaction_count,
        purchases=await m.purchase_totals(db, scope, period),
        active_branches=active_branches or 0,
        charts=[
            chart
            for chart in charts
            if chart.metric in {"earned_points", "redeemed_points"}
        ],
        recent_transactions=[
            MerchantDashboardTransaction.model_validate(row) for row in recent
        ],
        alerts=[MerchantDashboardBranch.model_validate(row) for row in rows],
    )


def _customer_visits(scope: m.Scope, period: Period, currency: str | None):
    historical = period.model_copy(
        update={"current": Interval(start=None, end=period.as_of)}
    )
    tx = m.ledger(
        scope,
        historical,
        effective_kinds=(TransactionType.EARN, TransactionType.REDEEM),
    ).c
    current, _ = m.period_predicates(tx.created_at, period)
    earn, redeem = (
        m.eligible(tx, TransactionType.EARN),
        m.eligible(tx, TransactionType.REDEEM),
    )
    spending = (
        func.sum(tx.purchase_amount).filter(earn, current, tx.currency == currency)
        if currency
        else null()
    )
    return (
        select(
            tx.customer_id,
            func.min(tx.created_at).filter(earn).label("first_visit"),
            func.max(tx.created_at).filter(earn).label("last_visit"),
            func.count().filter(earn, current).label("visits"),
            func.count().filter(redeem, current).label("redemptions"),
            func.coalesce(func.sum(tx.points_delta).filter(earn, current), 0).label(
                "earned_points"
            ),
            spending.label("spending"),
        )
        .where(earn | redeem)
        .group_by(tx.customer_id)
        .subquery()
    )


def _activity_cutoff(now: datetime, days: int) -> datetime:
    return datetime.combine(
        now.astimezone(BUSINESS_ZONE).date() - timedelta(days=days),
        time.min,
        BUSINESS_ZONE,
    )


async def customers(
    db: AsyncSession, scope: m.Scope, period: Period, filters: CustomerFilters
) -> CustomersReport:
    if filters.sort_by == "spending" and filters.currency is None:
        raise HTTPException(422, "Select a currency to rank recorded spending.")
    base = _customer_visits(scope, period, filters.currency)
    v = base.c
    active, at_risk = (
        _activity_cutoff(period.as_of, 30),
        _activity_cutoff(period.as_of, 60),
    )
    behavior = case(
        (v.last_visit.is_(None), "NEVER_VISITED"),
        (v.last_visit >= active, "ACTIVE"),
        (v.last_visit >= at_risk, "AT_RISK"),
        else_="INACTIVE",
    )
    matches = [
        Customer.merchant_id == scope.merchant,
        Customer.created_at < period.as_of,
    ]
    if scope.branch is not None:
        matches.append(
            or_(
                Customer.registration_branch_id == scope.branch,
                v.customer_id.is_not(None),
            )
        )
    population = (
        select(
            Customer.id,
            Customer.full_name.label("name"),
            Customer.is_active,
            Customer.created_at.label("registered_at"),
            Customer.registration_branch_id,
            *[
                func.coalesce(v[name], 0).label(name)
                for name in ("visits", "earned_points", "redemptions")
            ],
            v.spending,
            v.first_visit,
            v.last_visit,
            behavior.label("behavior"),
        )
        .outerjoin(
            base,
            Customer.id == v.customer_id,
        )
        .where(*matches)
        .cte("customer_population")
        .prefix_with("MATERIALIZED", dialect="postgresql")
    )
    c = population.c
    returning = (
        func.count().filter(c.visits > 0, c.first_visit < period.current.start)
        if period.current.start
        else literal(0)
    )
    totals = (
        select(
            func.count().label("population_size"),
            func.count().filter(c.visits > 0).label("engaged"),
            func.count().filter(c.visits >= 2).label("repeat"),
            returning.label("returning"),
            func.coalesce(func.sum(c.visits), 0).label("visit_sum"),
            func.max(c.last_visit).label("cohort_last_visit"),
            func.count().filter(c.behavior == "ACTIVE").label("active"),
            func.count().filter(c.behavior == "AT_RISK").label("at_risk"),
            func.count().filter(c.behavior == "INACTIVE").label("inactive"),
            func.count().filter(c.behavior == "NEVER_VISITED").label("never_visited"),
        )
        .select_from(population)
        .subquery()
    )
    selected = (
        select(population)
        .order_by(*order(c[filters.sort_by], c.id, filters.direction))
        .offset(
            (filters.page - 1) * filters.page_size,
        )
        .limit(filters.page_size)
        .subquery()
    )
    rows = (
        (
            await db.execute(
                select(totals, selected)
                .outerjoin(selected, true())
                .order_by(
                    *order(
                        selected.c[filters.sort_by], selected.c.id, filters.direction
                    ),
                )
            )
        )
        .mappings()
        .all()
    )
    counts = rows[0]
    total = counts["population_size"]
    page = PaginatedResponse(
        items=[
            CustomerRow.model_validate(row) for row in rows if row["id"] is not None
        ],
        total=total,
        page=filters.page,
        page_size=filters.page_size,
        total_pages=(total + filters.page_size - 1) // filters.page_size,
    )
    if page.items:
        tx = m.ledger(
            scope, period, previous=True, effective_kinds=(TransactionType.EARN,)
        )
        rows = await db.execute(
            m.purchase_query(tx, period, tx.c.customer_id).where(
                tx.c.customer_id.in_([item.id for item in page.items])
            )
        )
        by_id = {item.id: item for item in page.items}
        for row in rows:
            by_id[row.customer_id].purchases.append(m.purchase(row, period))
    _, new = await customer_counts(db, scope, period)
    r = registrations(scope).where(*period.current.contains(Customer.created_at))
    per_branch = (
        r.with_only_columns(
            Customer.registration_branch_id.label("branch_id"),
            func.count().label("count"),
            maintain_column_froms=True,
        )
        .group_by(Customer.registration_branch_id)
        .subquery()
    )
    registration_page = await paginate(
        db,
        select(
            Branch.id.label("branch_id"),
            Branch.name,
            Branch.name_ar,
            Branch.name_en,
            func.coalesce(per_branch.c.count, 0).label("count"),
        )
        .outerjoin(per_branch, per_branch.c.branch_id == Branch.id)
        .where(
            Branch.merchant_id == scope.merchant,
            Branch.id == scope.branch if scope.branch else literal(True),
        )
        .order_by(per_branch.c.count.desc().nulls_last(), Branch.id),
        RegistrationRow,
        page=filters.page,
        page_size=filters.page_size,
        use_mappings=True,
    )
    purchases, purchases_chart = await m.purchase_report(db, scope, period)
    charts = [
        await m.count_chart(db, r, Customer.created_at, period, "new_customers"),
        purchases_chart,
    ]
    behavior_totals = Behavior(
        total_customers=total,
        returning_customers=counts["returning"],
        engaged_customers=counts["engaged"],
        repeat_customers=counts["repeat"],
        repeat_rate=m.ratio(counts["repeat"], counts["engaged"], percent=True),
        average_visits=m.ratio(counts["visit_sum"], counts["engaged"]),
        last_visit=counts["cohort_last_visit"],
        active=counts["active"],
        at_risk=counts["at_risk"],
        inactive=counts["inactive"],
        never_visited=counts["never_visited"],
    )
    return CustomersReport(
        period=period,
        merchant_id=scope.merchant,
        branch_id=scope.branch,
        new_customers=new,
        behavior=behavior_totals,
        purchases=purchases,
        customers=page,
        registrations_by_branch=registration_page,
        charts=charts,
    )


async def performance(
    db: AsyncSession,
    scope: m.Scope,
    period: Period,
    filters: BranchFilters | PerformanceFilters,
    *,
    employees: bool,
) -> PerformanceReport:
    if filters.sort_by == "purchases" and filters.currency is None:
        raise HTTPException(422, "Select a currency to sort recorded purchases.")
    entries = m.ledger(scope, period, previous=True)
    t = entries.c
    key = t.actor_user_id if employees else t.branch_id
    current, _ = m.period_predicates(t.created_at, period)
    activity = (
        select(
            key.label("entity_id"),
            *m.activity_columns(t, period),
            func.sum(t.purchase_amount)
            .filter(
                current,
                t.currency == filters.currency,
                m.eligible(t, TransactionType.EARN),
            )
            .label("purchases"),
        )
        .group_by(key)
        .subquery()
    )
    current_registration, previous_registration = m.period_predicates(
        Customer.created_at, period
    )
    if employees:
        source, name = User, User.full_name
        grouping = AuditLog.actor_user_id
        base = credited_registrations(scope, period)
        base_filters = [User.role_id == EMPLOYEE_ROLE]
        if scope.employee is not None:
            base_filters.append(User.id == scope.employee)
    else:
        source, name = Branch, Branch.name
        grouping = Customer.registration_branch_id
        base = registrations(scope).where(*period.scan(Customer.created_at))
        base_filters = [Branch.id == scope.branch] if scope.branch else []
    registration = (
        base.with_only_columns(
            grouping.label("entity_id"),
            func.count(func.distinct(Customer.id))
            .filter(current_registration)
            .label("registrations"),
            func.count(func.distinct(Customer.id))
            .filter(previous_registration)
            .label("previous_registrations"),
            maintain_column_froms=True,
        )
        .group_by(grouping)
        .subquery()
    )
    names = (
        (name.label("name"),)
        if employees
        else (Branch.name, Branch.name_ar, Branch.name_en)
    )
    roster = (
        select(
            source.id,
            *names,
            source.is_active,
            *[
                func.coalesce(activity.c[field], 0).label(field)
                for field in (
                    "visits",
                    "earned_points",
                    "redeemed_points",
                    "redemptions",
                    "reversals",
                    "customers_served",
                    "purchases",
                )
            ],
            *[
                activity.c[key]
                for key in (
                    "visits_previous",
                    "earned_points_previous",
                    "redeemed_points_previous",
                    "redemptions_previous",
                    "reversals_previous",
                    "last_activity",
                )
            ],
            func.coalesce(registration.c.registrations, 0).label("registrations"),
            func.coalesce(registration.c.previous_registrations, 0).label(
                "previous_registrations"
            ),
        )
        .outerjoin(
            activity,
            activity.c.entity_id == source.id,
        )
        .outerjoin(registration, registration.c.entity_id == source.id)
        .where(source.merchant_id == scope.merchant, *base_filters)
    )
    if employees and scope.branch is not None:
        roster = roster.where(
            or_(
                User.branch_id == scope.branch,
                activity.c.entity_id.is_not(None),
                registration.c.entity_id.is_not(None),
            )
        )
    group = roster.subquery()
    sort = {"customers": "customers_served"}.get(filters.sort_by, filters.sort_by)
    # Reuse bounded paging while keeping the aggregate row available for comparisons.
    total = await db.scalar(select(func.count()).select_from(group)) or 0
    rows = (
        (
            await db.execute(
                select(group)
                .order_by(*order(group.c[sort], group.c.id, filters.direction))
                .offset((filters.page - 1) * filters.page_size)
                .limit(filters.page_size)
            )
        )
        .mappings()
        .all()
        if total
        else []
    )
    items = [
        PerformanceRow(
            id=row["id"],
            name=row["name"],
            name_ar=row.get("name_ar"),
            name_en=row.get("name_en"),
            is_active=row["is_active"],
            registrations=m.change(
                row["registrations"],
                row["previous_registrations"] if period.previous else None,
            ),
            activity=m.activity(row, period),
        )
        for row in rows
    ]
    if items:
        grouped = {item.id: item for item in items}
        for row in await db.execute(
            m.purchase_query(entries, period, key).where(key.in_(list(grouped)))
        ):
            grouped[row[0]].purchases.append(m.purchase(row, period))
        if not employees:
            denominator = {
                item.currency: item.total.current
                for item in await m.purchase_totals(db, m.Scope(scope.merchant), period)
            }
            for item in items:
                item.contribution_percent = {
                    part.currency: m.ratio(
                        part.total.current,
                        denominator.get(part.currency, 0),
                        percent=True,
                    )
                    for part in item.purchases
                }
    weekdays, hours = await m.activity_clock(db, scope, period)
    return PerformanceReport(
        period=period,
        merchant_id=scope.merchant,
        branch_id=scope.branch,
        employee_id=scope.employee,
        performance=PaginatedResponse(
            items=items,
            total=total,
            page=filters.page,
            page_size=filters.page_size,
            total_pages=(total + filters.page_size - 1) // filters.page_size,
        ),
        weekdays=weekdays,
        hours=hours,
    )


async def loyalty(
    db: AsyncSession, scope: m.Scope, period: Period, options: LoyaltyFilters
) -> LoyaltyReport:
    if scope.branch is None:
        balance = select(func.coalesce(func.sum(Customer.points_balance), 0)).where(
            Customer.merchant_id == scope.merchant
        )
    else:
        balance = select(
            func.coalesce(func.sum(CustomerBranchBalance.points_balance), 0)
        ).where(
            CustomerBranchBalance.merchant_id == scope.merchant,
            CustomerBranchBalance.branch_id == scope.branch,
        )
    t = m.ledger(scope, period, reward_names=True).c
    rewards = select(
        t.reward_id,
        func.coalesce(t.reward_name, "Reward").label("name"),
        t.reward_name_ar.label("name_ar"),
        t.reward_name_en.label("name_en"),
        func.count().over(partition_by=t.reward_id).label("count"),
    ).where(m.eligible(t, TransactionType.REDEEM))
    rewards = (
        rewards.distinct(t.reward_id)
        .order_by(t.reward_id, t.created_at.desc(), t.id.desc())
        .subquery()
    )
    page = await paginate(
        db,
        select(rewards).order_by(
            *order(rewards.c.count, rewards.c.reward_id, options.direction)
        ),
        RewardRank,
        page=options.page,
        page_size=options.page_size,
        use_mappings=True,
    )
    counts = None
    if options.include_transaction_counts:
        tx = LoyaltyTransaction.__table__.c
        rows = await db.execute(
            select(tx.transaction_type, func.count())
            .where(
                *scope.transactions(tx),
                *period.current.contains(tx.created_at),
            )
            .group_by(tx.transaction_type)
        )
        counts = {kind: count for kind, count in rows}
    total_rewards, active_rewards = None, None
    if options.include_reward_counts:
        total_rewards, active_rewards = (
            await db.execute(
                select(
                    func.count(),
                    func.count().filter(Reward.is_active),
                ).where(
                    Reward.merchant_id == scope.merchant,
                    Reward.program_type == m.report_unit(scope),
                )
            )
        ).one()
    return LoyaltyReport(
        period=period,
        merchant_id=scope.merchant,
        branch_id=scope.branch,
        outstanding_points=await db.scalar(balance),
        activity=await m.activity_totals(db, scope, period),
        rewards=page,
        charts=await m.activity_chart(
            db,
            scope,
            period,
            include_transaction_counts=options.include_transaction_counts,
        ),
        transaction_counts=counts,
        reward_count=total_rewards,
        active_reward_count=active_rewards,
    )


async def recent(
    db: AsyncSession,
    scope: m.Scope,
    period: Period,
    limit: int,
    *,
    registrations_visible: bool = True,
    transactions_visible: bool = True,
) -> list[RecentActivity]:
    sources = []
    if registrations_visible:
        query = (
            registrations(scope)
            if scope.employee is None
            else credited_registrations(scope, period).distinct()
        )
        sources.append(
            query.where(*period.current.contains(Customer.created_at))
            .with_only_columns(
                Customer.id,
                Customer.created_at.label("at"),
                literal("REGISTRATION").label("kind"),
                (
                    Customer.full_name
                    if scope.employee is None
                    else cast(null(), String)
                ).label("name"),
                cast(null(), Numeric).label("amount"),
                cast(null(), String).label("currency"),
                cast(null(), Numeric).label("points_delta"),
                cast(null(), String).label("program_type"),
                maintain_column_froms=True,
            )
            .order_by(Customer.created_at.desc(), Customer.id.desc())
            .limit(limit)
        )
    if transactions_visible:
        t = m.ledger(scope, period).c
        sources.append(
            select(
                t.id,
                t.created_at.label("at"),
                cast(t.transaction_type, String).label("kind"),
                cast(null(), String).label("name"),
                cast(null(), Numeric).label("amount"),
                cast(null(), String).label("currency"),
                t.original_delta.label("points_delta"),
                cast(t.program_type, String).label("program_type"),
            )
            .where(t.effective)
            .order_by(t.created_at.desc(), t.id.desc())
            .limit(limit)
        )
    if not sources:
        return []
    combined = (union_all(*sources) if len(sources) > 1 else sources[0]).subquery()
    rows = (
        await db.execute(
            select(combined)
            .order_by(combined.c.at.desc(), combined.c.id.desc())
            .limit(limit)
        )
    ).mappings()
    return [RecentActivity.model_validate(row) for row in rows]

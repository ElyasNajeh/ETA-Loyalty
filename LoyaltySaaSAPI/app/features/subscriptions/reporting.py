from datetime import datetime, time, timedelta
from decimal import ROUND_HALF_UP
from uuid import UUID

from sqlalchemy import (
    DateTime,
    String,
    case,
    cast,
    column,
    func,
    literal_column,
    or_,
    select,
    true,
)
from sqlalchemy.dialects.postgresql import TSTZRANGE
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.business_time import BUSINESS_ZONE
from app.features.branches.model import Branch
from app.features.merchants.model import Merchant
from app.features.subscriptions.access import period_range
from app.features.subscriptions.model import (
    CoveredBranch,
    Payment,
    PaymentMethod,
    PaymentType,
    Plan,
    Subscription,
    SubscriptionStatus,
)
from app.features.subscriptions.pricing import ZERO
from app.features.subscriptions.schema import (
    AnalyticsFilters,
    BranchCoverage,
    BranchSubscriptionFilters,
    BranchSubscriptionRow,
    CoverageBranch,
    CoverageFilters,
    DateRange,
    MerchantSubscriptionFilters,
    MerchantSubscriptionRow,
    OwnerBranchFilters,
    OwnerBranchSubscription,
    PaymentFilters,
    PaymentSummary,
    PaymentView,
    PeriodFilters,
    PeriodView,
    PlatformPaymentView,
    RevenueByMerchant,
    RevenueMonth,
    SubscriptionAnalytics,
    SubscriptionView,
    SubscriptionWorkspaceSummary,
)
from app.features.users.model import User
from app.shared.bilingual import translated_search, translated_sort
from app.shared.pagination import PaginatedResponse, paginate


def _window(timestamp, dates: DateRange):
    bounds = []
    if dates.date_from is not None:
        bounds.append(
            timestamp >= datetime.combine(dates.date_from, time.min, BUSINESS_ZONE)
        )
    if dates.date_to is not None:
        bounds.append(
            timestamp
            < datetime.combine(
                dates.date_to + timedelta(days=1), time.min, BUSINESS_ZONE
            )
        )
    return bounds


def _search_identifier(value: str) -> UUID | None:
    try:
        return UUID(value)
    except ValueError:
        return None


def valid_discount(original, paid):
    return func.greatest(original - paid, 0)


def _payment_count(rows):
    identity = case(
        (rows.batch_id.is_not(None), func.concat("batch:", rows.batch_id)),
        else_=func.concat("payment:", rows.id),
    )
    return func.count(func.distinct(identity)).filter(rows.amount > 0)


def _continuous_end(union, now: datetime, outer):
    spans = func.unnest(union).table_valued(column("span", TSTZRANGE)).render_derived()
    return (
        select(func.upper(spans.c.span))
        .where(
            spans.c.span.bool_op("@>")(cast(now, DateTime(timezone=True))),
        )
        .correlate(outer)
        .scalar_subquery()
    )


def _coverage_end(merchant, now: datetime):
    union = (
        select(func.range_agg(period_range()))
        .where(
            Subscription.merchant_id == merchant,
            Subscription.expires_at > now,
        )
        .correlate(Merchant)
        .scalar_subquery()
    )
    return _continuous_end(union, now, Merchant)


async def branch_coverage(
    db: AsyncSession, merchant: UUID, period_id: UUID
) -> list[BranchCoverage]:
    rows = (
        await db.execute(
            select(
                Branch.id, Branch.name, Branch.name_ar, Branch.name_en, Branch.is_active
            )
            .join(
                CoveredBranch,
                (CoveredBranch.branch_id == Branch.id)
                & (CoveredBranch.merchant_id == Branch.merchant_id),
            )
            .where(
                CoveredBranch.merchant_id == merchant,
                CoveredBranch.subscription_id == period_id,
            )
            .order_by(Branch.name, Branch.id)
        )
    ).mappings()
    return [BranchCoverage.model_validate(row) for row in rows]


async def coverage_branches(
    db: AsyncSession, merchant: UUID, filters: CoverageFilters
) -> PaginatedResponse[CoverageBranch]:
    covered = (
        select(CoveredBranch.branch_id)
        .where(
            CoveredBranch.merchant_id == merchant,
            CoveredBranch.branch_id == Branch.id,
            CoveredBranch.subscription_id == filters.period_id,
        )
        .exists()
    )
    query = select(
        Branch.id,
        Branch.name,
        Branch.name_ar,
        Branch.name_en,
        Branch.is_active,
        covered.label("covered"),
    ).where(Branch.merchant_id == merchant)
    if filters.covered is not None:
        query = query.where(covered == filters.covered)
    if filters.search:
        query = query.where(translated_search(Branch, filters.search, "name"))
    if filters.is_active is not None:
        query = query.where(Branch.is_active == filters.is_active)
    name = translated_sort(Branch, "name", filters.sort_language)
    query = query.order_by(*_order(name, Branch.id, filters.sort_direction))
    return await paginate(
        db,
        query,
        CoverageBranch,
        page=filters.page,
        page_size=filters.page_size,
        use_mappings=True,
    )


async def detail(
    db: AsyncSession, merchant: UUID, now: datetime, *, include_branches: bool = True
) -> SubscriptionView:
    row = (
        await db.execute(
            select(Subscription, _coverage_end(merchant, now))
            .where(
                Subscription.merchant_id == merchant,
                Subscription.starts_at <= now,
            )
            .order_by(
                (Subscription.expires_at > now).desc(),
                (
                    (Subscription.expires_at > now)
                    & (Subscription.subscription_type != Plan.TRIAL)
                ).desc(),
                Subscription.starts_at.desc(),
                Subscription.id.desc(),
            )
            .limit(1)
        )
    ).one_or_none()
    if row is None:
        return SubscriptionView(
            merchant_id=merchant,
            status=SubscriptionStatus.INACTIVE,
            period=None,
            covered_branches=[],
            coverage_ends_at=None,
            remaining_days=None,
        )
    period, coverage_end = row
    branches = []
    if include_branches:
        if coverage_end is None:
            branches = await branch_coverage(db, merchant, period.id)
        else:
            active = select(CoveredBranch.branch_id).where(
                CoveredBranch.merchant_id == merchant,
                CoveredBranch.starts_at <= now,
                CoveredBranch.expires_at > now,
            )
            rows = (
                await db.execute(
                    select(
                        Branch.id,
                        Branch.name,
                        Branch.name_ar,
                        Branch.name_en,
                        Branch.is_active,
                    )
                    .where(Branch.merchant_id == merchant, Branch.id.in_(active))
                    .order_by(Branch.name, Branch.id)
                )
            ).mappings()
            branches = [BranchCoverage.model_validate(row) for row in rows]
    if coverage_end is None:
        state, days, reminder = SubscriptionStatus.EXPIRED, 0, "EXPIRED"
    else:
        state = (
            SubscriptionStatus.TRIAL
            if period.subscription_type == Plan.TRIAL
            else SubscriptionStatus.ACTIVE
        )
        days = (
            coverage_end.astimezone(BUSINESS_ZONE).date()
            - now.astimezone(BUSINESS_ZONE).date()
        ).days
        reminder = next(
            (threshold for threshold in (1, 3, 7, 14, 30) if days <= threshold), None
        )
    return SubscriptionView(
        merchant_id=merchant,
        status=state,
        period=PeriodView.model_validate(period),
        covered_branches=branches,
        coverage_ends_at=coverage_end or period.expires_at,
        remaining_days=days,
        reminder=reminder,
    )


def _order(column, tie, direction: str):
    return (
        (column.desc().nulls_last(), tie.desc())
        if direction == "desc"
        else (column.asc().nulls_last(), tie.asc())
    )


async def periods(
    db: AsyncSession, filters: PeriodFilters, merchant: UUID | None = None
) -> PaginatedResponse[PeriodView]:
    query = select(Subscription).where(*_window(Subscription.starts_at, filters))
    if tenant := merchant or filters.merchant_id:
        query = query.where(Subscription.merchant_id == tenant)
    if filters.branch_id is not None:
        query = query.where(
            select(CoveredBranch.branch_id)
            .where(
                CoveredBranch.subscription_id == Subscription.id,
                CoveredBranch.branch_id == filters.branch_id,
            )
            .exists()
        )
    if filters.subscription_type is not None:
        query = query.where(Subscription.subscription_type == filters.subscription_type)
    if filters.scheduled is not None:
        future = Subscription.starts_at > func.statement_timestamp()
        query = query.where(future if filters.scheduled else ~future)
    if filters.search:
        matches = [
            translated_search(Merchant, filters.search, "name"),
            cast(Subscription.subscription_type, String).icontains(
                filters.search, autoescape=True
            ),
        ]
        if identifier := _search_identifier(filters.search):
            matches.append(Subscription.id == identifier)
        query = query.join(Merchant).where(or_(*matches))
    query = query.order_by(
        *_order(
            getattr(Subscription, filters.sort_by),
            Subscription.id,
            filters.sort_direction,
        )
    )
    return await paginate(
        db, query, PeriodView, page=filters.page, page_size=filters.page_size
    )


def _payment_branch():
    single = (
        select(CoveredBranch.branch_id)
        .join(Subscription, Subscription.id == CoveredBranch.subscription_id)
        .where(
            CoveredBranch.subscription_id == Payment.subscription_id,
            Subscription.branch_count == 1,
        )
        .correlate(Payment)
        .scalar_subquery()
    )
    return func.coalesce(Payment.branch_id, single)


def _payment_query(
    filters: PaymentFilters, merchant: UUID | None = None, *, joined: bool = False
):
    query = select(Payment).where(*_window(Payment.paid_at, filters))
    if filters.search or joined:
        query = query.join(Merchant, Merchant.id == Payment.merchant_id)
        query = query.outerjoin(
            Branch,
            (Branch.id == _payment_branch())
            & (Branch.merchant_id == Payment.merchant_id),
        )
    if tenant := merchant or filters.merchant_id:
        query = query.where(Payment.merchant_id == tenant)
    if filters.payment_type is not None:
        query = query.where(Payment.payment_type == filters.payment_type)
    if filters.payment_method is not None:
        query = query.where(Payment.payment_method == filters.payment_method)
    if filters.branch_id is not None:
        query = query.where(_payment_branch() == filters.branch_id)
    if filters.batch_id is not None:
        query = query.where(Payment.batch_id == filters.batch_id)
    if filters.search:
        matches = [
            translated_search(Merchant, filters.search, "name"),
            Payment.notes.icontains(filters.search, autoescape=True),
            translated_search(Branch, filters.search, "name"),
        ]
        if identifier := _search_identifier(filters.search):
            matches.extend(
                (
                    Payment.id == identifier,
                    Payment.subscription_id == identifier,
                    Payment.batch_id == identifier,
                    Branch.id == identifier,
                )
            )
        query = query.where(or_(*matches))
    return query


async def payments(
    db: AsyncSession, filters: PaymentFilters, merchant: UUID | None = None
) -> PaginatedResponse[PaymentView]:
    query = _payment_query(filters, merchant)
    query = query.order_by(
        *_order(getattr(Payment, filters.sort_by), Payment.id, filters.sort_direction)
    )
    return await paginate(
        db, query, PaymentView, page=filters.page, page_size=filters.page_size
    )


async def platform_payments(
    db: AsyncSession, filters: PaymentFilters
) -> PaginatedResponse[PlatformPaymentView]:
    recorder = func.coalesce(
        Payment.pricing_snapshot["receipt"]["recorder"].astext, User.full_name
    )
    snapshot = Payment.pricing_snapshot["receipt"]["merchant"]
    branch = Payment.pricing_snapshot["receipt"]["branch"]
    labels = [
        getattr(Payment, key) for key in PaymentView.model_fields if key != "currency"
    ]
    query = (
        _payment_query(filters, joined=True)
        .join(User, User.id == Payment.recorded_by)
        .with_only_columns(
            *labels,
            *(
                case(
                    (snapshot.is_not(None), snapshot[key].astext),
                    else_=getattr(Merchant, key),
                ).label(key)
                for key in ("name", "name_ar", "name_en")
            ),
            recorder.label("recorder_name"),
            Branch.id.label("allocation_branch_id"),
            *(
                func.coalesce(branch[key].astext, getattr(Branch, key)).label(
                    f"branch_{key}"
                )
                for key in ("name", "name_ar", "name_en")
            ),
        )
        .order_by(
            *_order(
                getattr(Payment, filters.sort_by), Payment.id, filters.sort_direction
            )
        )
    )
    return await paginate(
        db,
        query,
        PlatformPaymentView,
        page=filters.page,
        page_size=filters.page_size,
        use_mappings=True,
    )


async def payment_summary(db: AsyncSession, filters: PaymentFilters) -> PaymentSummary:
    p = (
        _payment_query(filters)
        .with_only_columns(
            Payment.id, Payment.batch_id, Payment.amount, Payment.payment_method
        )
        .subquery()
        .c
    )
    row = (
        (
            await db.execute(
                select(
                    func.coalesce(func.sum(p.amount), 0).label("total"),
                    _payment_count(p).label("count"),
                    func.coalesce(
                        func.sum(p.amount).filter(
                            p.payment_method == PaymentMethod.CASH
                        ),
                        0,
                    ).label("cash"),
                    func.coalesce(
                        func.sum(p.amount).filter(
                            p.payment_method == PaymentMethod.BANK_TRANSFER
                        ),
                        0,
                    ).label("bank_transfer"),
                )
            )
        )
        .mappings()
        .one()
    )
    return PaymentSummary.model_validate(row)


def merchant_states(
    now: datetime,
    filters: MerchantSubscriptionFilters | None = None,
    *,
    merchant_id: UUID | None = None,
):
    period = (
        select(
            Subscription.id,
            Subscription.subscription_type,
            Subscription.starts_at,
            Subscription.expires_at,
            Subscription.original_price,
            Subscription.final_price,
            Subscription.branch_count,
        )
        .where(
            Subscription.merchant_id == Merchant.id,
            Subscription.starts_at <= now,
        )
        .order_by(
            (Subscription.expires_at > now).desc(),
            (
                (Subscription.expires_at > now)
                & (Subscription.subscription_type != Plan.TRIAL)
            ).desc(),
            Subscription.starts_at.desc(),
            Subscription.id.desc(),
        )
        .limit(1)
        .lateral("latest_subscription")
    )
    end = _coverage_end(Merchant.id, now)
    active_branches = (
        select(func.count(CoveredBranch.branch_id))
        .where(
            CoveredBranch.merchant_id == Merchant.id,
            CoveredBranch.starts_at <= now,
            CoveredBranch.expires_at > now,
        )
        .correlate(Merchant)
        .scalar_subquery()
    )
    status = case(
        (period.c.id.is_(None), SubscriptionStatus.INACTIVE.value),
        (period.c.expires_at <= now, SubscriptionStatus.EXPIRED.value),
        (period.c.subscription_type == Plan.TRIAL, SubscriptionStatus.TRIAL.value),
        else_=SubscriptionStatus.ACTIVE.value,
    )
    query = select(
        Merchant.id.label("merchant_id"),
        Merchant.name,
        Merchant.name_ar,
        Merchant.name_en,
        Merchant.is_active,
        Merchant.created_at,
        Merchant.phone.label("whatsapp_phone"),
        status.label("status"),
        period.c.subscription_type,
        period.c.starts_at,
        period.c.expires_at,
        period.c.original_price,
        period.c.final_price,
        case((period.c.expires_at > now, end), else_=period.c.expires_at).label(
            "coverage_ends_at"
        ),
        case(
            (period.c.expires_at > now, active_branches),
            else_=func.coalesce(period.c.branch_count, 0),
        ).label("branch_count"),
    ).outerjoin(period, true())
    if merchant_id is not None:
        query = query.where(Merchant.id == merchant_id)
    if filters is not None:
        if filters.search:
            query = query.where(
                or_(
                    translated_search(Merchant, filters.search, "name"),
                    Merchant.slug.icontains(filters.search, autoescape=True),
                )
            )
        if filters.is_active is not None:
            query = query.where(Merchant.is_active == filters.is_active)
        if filters.status is not None:
            query = query.where(status == filters.status.value)
        if filters.subscription_type is not None:
            query = query.where(period.c.subscription_type == filters.subscription_type)
    states = query.subquery()
    days = case(
        (
            states.c.coverage_ends_at.is_not(None),
            func.greatest(
                0,
                func.date(func.timezone(BUSINESS_ZONE.key, states.c.coverage_ends_at))
                - now.astimezone(BUSINESS_ZONE).date(),
            ),
        )
    ).label("remaining_days")
    return select(states, days).subquery()


async def merchant_subscriptions(
    db: AsyncSession,
    filters: MerchantSubscriptionFilters,
    now: datetime,
) -> PaginatedResponse[MerchantSubscriptionRow]:
    states = merchant_states(now, filters)
    query = select(states).where(*_window(states.c.coverage_ends_at, filters))
    if filters.remaining_days_max is not None:
        query = query.where(
            states.c.coverage_ends_at > now,
            states.c.remaining_days <= filters.remaining_days_max,
        )
    column = (
        translated_sort(states.c, "name", filters.sort_language)
        if filters.sort_by == "name"
        else states.c[filters.sort_by]
    )
    query = query.order_by(
        *_order(column, states.c.merchant_id, filters.sort_direction)
    )
    return await paginate(
        db,
        query,
        MerchantSubscriptionRow,
        page=filters.page,
        page_size=filters.page_size,
        use_mappings=True,
    )


async def subscription_summary(
    db: AsyncSession, now: datetime
) -> SubscriptionWorkspaceSummary:
    return await _subscription_counts(db, merchant_states(now).c, now)


async def _subscription_counts(
    db: AsyncSession, states, now: datetime, operational=None
) -> SubscriptionWorkspaceSummary:
    thresholds = (1, 3, 7, 14, 30)
    eligible = operational if operational is not None else true()
    row = (
        await db.execute(
            select(
                *(
                    func.count().filter(states.status == status.value)
                    for status in (
                        SubscriptionStatus.ACTIVE,
                        SubscriptionStatus.TRIAL,
                        SubscriptionStatus.EXPIRED,
                        SubscriptionStatus.INACTIVE,
                    )
                ),
                func.count().filter(states.is_active.is_(False)),
                *(
                    func.count().filter(
                        eligible,
                        states.coverage_ends_at > now,
                        states.remaining_days <= days,
                    )
                    for days in thresholds
                ),
            )
        )
    ).one()
    return SubscriptionWorkspaceSummary(
        active=row[0],
        trial=row[1],
        expired=row[2],
        inactive=row[3],
        administratively_disabled=row[4],
        upcoming=dict(zip(thresholds, row[5:], strict=True)),
    )


def branch_states(
    filters: BranchSubscriptionFilters, now: datetime, *, branch_id: UUID | None = None
):
    period = (
        select(Subscription)
        .join(CoveredBranch, CoveredBranch.subscription_id == Subscription.id)
        .where(
            CoveredBranch.branch_id == Branch.id,
            CoveredBranch.starts_at <= now,
        )
        .order_by(CoveredBranch.starts_at.desc(), CoveredBranch.subscription_id.desc())
        .correlate(Branch)
        .limit(1)
        .lateral("branch_period")
    )
    prepaid = (
        select(func.min(CoveredBranch.starts_at))
        .join(Subscription, Subscription.id == CoveredBranch.subscription_id)
        .where(
            CoveredBranch.branch_id == Branch.id,
            CoveredBranch.starts_at > now,
            Subscription.subscription_type != Plan.TRIAL,
        )
        .correlate(Branch)
        .scalar_subquery()
    )
    status = case(
        (period.c.id.is_(None), SubscriptionStatus.INACTIVE.value),
        (period.c.expires_at <= now, SubscriptionStatus.EXPIRED.value),
        (period.c.subscription_type == Plan.TRIAL, SubscriptionStatus.TRIAL.value),
        else_=SubscriptionStatus.ACTIVE.value,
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
        .where(
            CoveredBranch.branch_id == Branch.id,
            CoveredBranch.expires_at > now,
        )
        .correlate(Branch)
        .scalar_subquery()
    )
    end = func.coalesce(_continuous_end(ranges, now, Branch), period.c.expires_at)
    days = case(
        (
            period.c.expires_at.is_not(None),
            func.greatest(
                0,
                func.date(func.timezone(BUSINESS_ZONE.key, end))
                - now.astimezone(BUSINESS_ZONE).date(),
            ),
        )
    )
    query = (
        select(
            Merchant.id.label("merchant_id"),
            Merchant.name,
            Merchant.name_ar,
            Merchant.name_en,
            Merchant.phone.label("whatsapp_phone"),
            Merchant.is_active.label("merchant_active"),
            Branch.id.label("branch_id"),
            Branch.is_active,
            *(
                getattr(Branch, key).label(f"branch_{key}")
                for key in ("name", "name_ar", "name_en")
            ),
            status.label("status"),
            period.c.subscription_type,
            period.c.starts_at,
            period.c.expires_at,
            end.label("coverage_ends_at"),
            case((period.c.branch_count == 1, period.c.original_price)).label(
                "original_price"
            ),
            case((period.c.branch_count == 1, period.c.final_price)).label(
                "final_price"
            ),
            func.coalesce(period.c.branch_count, 0).label("branch_count"),
            days.label("remaining_days"),
            prepaid.label("prepaid_starts_at"),
        )
        .select_from(Branch)
        .join(Merchant, Merchant.id == Branch.merchant_id)
        .outerjoin(period, true())
    )
    if filters.merchant_id is not None:
        query = query.where(Branch.merchant_id == filters.merchant_id)
    if branch_id is not None:
        query = query.where(Branch.id == branch_id)
    if filters.search:
        query = query.where(
            or_(
                translated_search(Branch, filters.search, "name"),
                translated_search(Merchant, filters.search, "name"),
                Merchant.slug.icontains(filters.search, autoescape=True),
            )
        )
    if filters.is_active is not None:
        query = query.where(Branch.is_active == filters.is_active)
    if filters.subscription_type is not None:
        query = query.where(period.c.subscription_type == filters.subscription_type)
    if filters.status is not None:
        query = query.where(status == filters.status.value)
    if filters.remaining_days_max is not None:
        query = query.where(
            Branch.is_active,
            Merchant.is_active,
            period.c.expires_at > now,
            days <= filters.remaining_days_max,
        )
    return query.where(*_window(end, filters)).subquery()


async def branch_subscriptions(
    db: AsyncSession, filters: BranchSubscriptionFilters, now: datetime
) -> PaginatedResponse[BranchSubscriptionRow]:
    states = branch_states(filters, now)
    sort = (
        translated_sort(states.c, filters.sort_by, filters.sort_language)
        if filters.sort_by != "coverage_ends_at"
        else states.c.coverage_ends_at
    )
    query = select(states).order_by(
        *_order(sort, states.c.branch_id, filters.sort_direction)
    )
    return await paginate(
        db,
        query,
        BranchSubscriptionRow,
        page=filters.page,
        page_size=filters.page_size,
        use_mappings=True,
    )


async def owner_branch_subscriptions(
    db: AsyncSession,
    merchant_id: UUID,
    filters: OwnerBranchFilters,
    now: datetime,
) -> PaginatedResponse[OwnerBranchSubscription]:
    scoped = filters.model_copy(update={"merchant_id": merchant_id})
    states = branch_states(scoped, now, branch_id=filters.branch_id)
    sort = (
        states.c.coverage_ends_at
        if filters.sort_by == "coverage_ends_at"
        else translated_sort(
            states.c,
            filters.sort_by,
            filters.sort_language,
        )
    )
    query = (
        select(
            states, Branch.address, Branch.address_ar, Branch.address_en, Branch.phone
        )
        .join(
            Branch,
            (Branch.id == states.c.branch_id)
            & (Branch.merchant_id == states.c.merchant_id),
        )
        .order_by(*_order(sort, states.c.branch_id, filters.sort_direction))
    )
    return await paginate(
        db,
        query,
        OwnerBranchSubscription,
        page=filters.page,
        page_size=filters.page_size,
        use_mappings=True,
    )


async def branch_summary(
    db: AsyncSession, filters: BranchSubscriptionFilters, now: datetime
) -> SubscriptionWorkspaceSummary:
    states = branch_states(filters, now).c
    return await _subscription_counts(
        db, states, now, states.is_active & states.merchant_active
    )


async def analytics(
    db: AsyncSession, filters: AnalyticsFilters, now: datetime
) -> SubscriptionAnalytics:
    window = _window(Payment.paid_at, filters)
    confirmed = (
        select(
            Payment.id,
            Payment.batch_id,
            Payment.merchant_id,
            Payment.paid_at,
            Payment.amount,
            Payment.payment_method,
            Payment.payment_type,
            Payment.original_amount,
        )
        .where(*window)
        .subquery()
    )
    p = confirmed.c
    count, gross, discounts = (
        await db.execute(
            select(
                _payment_count(p),
                func.coalesce(func.sum(p.amount), 0),
                func.coalesce(
                    func.sum(valid_discount(p.original_amount, p.amount)).filter(
                        p.original_amount.is_not(None)
                    ),
                    0,
                ),
            )
        )
    ).one()
    by_type = {kind: ZERO for kind in PaymentType}
    by_method = {kind: ZERO for kind in PaymentMethod}
    renewals = 0
    for kind, method, amount, operations in await db.execute(
        select(
            p.payment_type, p.payment_method, func.sum(p.amount), func.count()
        ).group_by(p.payment_type, p.payment_method)
    ):
        by_type[kind] += amount
        by_method[method] += amount
        if kind == PaymentType.RENEWAL:
            renewals += operations
    by_merchant = select(
        p.merchant_id,
        Merchant.name,
        Merchant.name_ar,
        Merchant.name_en,
        func.sum(p.amount).label("amount"),
        _payment_count(p).label("payment_count"),
    ).join(Merchant, Merchant.id == p.merchant_id)
    by_merchant = by_merchant.group_by(p.merchant_id, Merchant.id).order_by(
        func.sum(p.amount).desc(), p.merchant_id
    )
    merchant_revenue = await paginate(
        db,
        by_merchant,
        RevenueByMerchant,
        page=filters.page,
        page_size=filters.page_size,
        use_mappings=True,
    )
    month = func.date(
        func.date_trunc("month", func.timezone(BUSINESS_ZONE.key, p.paid_at))
    )
    trends = (
        (
            await db.execute(
                select(
                    month.label("month"),
                    func.sum(p.amount).label("amount"),
                    _payment_count(p).label("payment_count"),
                )
                .group_by(month)
                .order_by(month.desc())
                .limit(24)
            )
        )
        .mappings()
        .all()
    )
    states = merchant_states(now).c
    statuses = {state: 0 for state in SubscriptionStatus}
    plans = dict.fromkeys((Plan.ANNUAL, Plan.SEMI_ANNUAL), 0)
    disabled = upcoming = branches = 0
    for status, plan, size, inactive, due, covered_branches in await db.execute(
        select(
            states.status,
            states.subscription_type,
            func.count(),
            func.count().filter(states.is_active.is_(False)),
            func.count().filter(
                states.remaining_days <= 30, states.coverage_ends_at > now
            ),
            func.sum(states.branch_count),
        ).group_by(states.status, states.subscription_type)
    ):
        state = SubscriptionStatus(status)
        statuses[state] += size
        disabled += inactive
        upcoming += due
        if state == SubscriptionStatus.ACTIVE:
            plans[plan] += size
        if state in (SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIAL):
            branches += covered_branches
    historical = dict.fromkeys(Plan, 0)
    historical.update(
        (
            await db.execute(
                select(Subscription.subscription_type, func.count())
                .where(
                    *_window(Subscription.starts_at, filters),
                    Subscription.starts_at <= now,
                )
                .group_by(Subscription.subscription_type)
            )
        ).all()
    )
    return SubscriptionAnalytics(
        as_of=now,
        revenue=gross,
        discounts=discounts,
        payment_count=count,
        average_payment=(gross / count if count else ZERO).quantize(
            ZERO, rounding=ROUND_HALF_UP
        ),
        revenue_by_type=by_type,
        revenue_by_method=by_method,
        revenue_by_merchant=merchant_revenue,
        monthly_revenue=[RevenueMonth.model_validate(row) for row in reversed(trends)],
        total_merchants=sum(statuses.values()),
        administratively_disabled_merchants=disabled,
        statuses=statuses,
        upcoming_30_day_expirations=upcoming,
        current_paid_plans=plans,
        historical_periods=historical,
        renewal_count=renewals,
        covered_branches=branches,
    )

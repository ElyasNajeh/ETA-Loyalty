from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from sqlalchemy import and_, case, func, literal, select, tuple_, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.business_time import BUSINESS_ZONE
from app.features.analytics.period import Period
from app.features.analytics.schema import (
    Activity,
    ActivityBucket,
    Change,
    ChartPoint,
    Purchases,
    Series,
)
from app.features.loyalty.history import reverses
from app.features.loyalty.model import (
    LoyaltySettings,
    LoyaltyTransaction,
    ProgramType,
    TransactionType,
)

CHART_SIZE = 120
ZERO = Decimal("0")


@dataclass(frozen=True)
class Scope:
    merchant: UUID | None = None
    branch: UUID | None = None
    employee: UUID | None = None

    def transactions(self, table):
        return tuple(
            column == value
            for column, value in (
                (table.merchant_id, self.merchant),
                (table.branch_id, self.branch),
                (table.actor_user_id, self.employee),
            )
            if value is not None
        )


def ratio(
    numerator, denominator, *, percent: bool = False, places: str = "0.01"
) -> Decimal | None:
    if denominator == 0:
        return None
    return (
        Decimal(numerator) * (100 if percent else 1) / Decimal(denominator)
    ).quantize(Decimal(places), rounding=ROUND_HALF_UP)


def change(current: int | Decimal, previous: int | Decimal | None) -> Change:
    delta = current - previous if previous is not None else None
    return Change(
        current=current,
        previous=previous,
        absolute=delta,
        percentage=ratio(delta, previous, percent=True)
        if previous and delta is not None
        else None,
    )


def report_unit(scope: Scope):
    if scope.merchant is None:
        return ProgramType.POINTS
    return func.coalesce(
        select(LoyaltySettings.program_type)
        .where(LoyaltySettings.merchant_id == scope.merchant)
        .scalar_subquery(),
        ProgramType.POINTS,
    )


def ledger(
    scope: Scope,
    period: Period,
    *,
    previous: bool = False,
    merchants=None,
    effective_kinds: tuple[TransactionType, ...] = (),
    reward_names: bool = False,
):
    tx = LoyaltyTransaction.__table__
    reversal = tx.alias("reversal")
    scoped = [*scope.transactions(tx.c)]
    if merchants is not None:
        scoped.append(tx.c.merchant_id.in_(merchants))
    bounds = (
        period.scan(tx.c.created_at)
        if previous
        else period.current.contains(tx.c.created_at)
    )
    effective = literal(True) if effective_kinds else reversal.c.id.is_(None)
    unit = report_unit(scope)
    query = select(
        tx.c.id,
        tx.c.merchant_id,
        tx.c.branch_id,
        tx.c.actor_user_id,
        tx.c.customer_id,
        tx.c.currency,
        tx.c.transaction_type,
        tx.c.created_at,
        case((tx.c.program_type == unit, tx.c.points_delta), else_=0).label(
            "points_delta"
        ),
        tx.c.points_delta.label("original_delta"),
        tx.c.program_type,
        tx.c.purchase_amount,
        tx.c.reward_id,
        effective.label("effective"),
    )
    if reward_names:
        query = query.add_columns(
            *(
                tx.c.reward_snapshot["name" + suffix]
                .as_string()
                .label("reward_name" + suffix)
                for suffix in ("", "_ar", "_en")
            )
        )
    if effective_kinds:
        undone = (
            select(literal(1))
            .where(
                reversal.c.reversed_transaction_id.is_not(None),
                reverses(reversal.c, tx.c),
            )
            .exists()
        )
        query = query.select_from(tx).where(
            tx.c.transaction_type.in_(effective_kinds), ~undone
        )
    else:
        query = query.select_from(tx.outerjoin(reversal, reverses(reversal.c, tx.c)))
    return query.where(*scoped, *bounds).subquery()


def eligible(tx, kind: TransactionType):
    return (tx.transaction_type == kind) & tx.effective


def period_predicates(column, period: Period):
    return (
        and_(*period.current.contains(column)),
        and_(*period.previous.contains(column))
        if period.previous is not None
        else literal(False),
    )


def activity_columns(tx, period: Period):
    current, previous = period_predicates(tx.created_at, period)
    visit = eligible(tx, TransactionType.EARN)
    redeem = eligible(tx, TransactionType.REDEEM)
    reverse = tx.transaction_type == TransactionType.REVERSAL
    columns = []
    for condition, suffix in ((current, ""), (previous, "_previous")):
        columns.extend(
            (
                func.count().filter(visit, condition).label("visits" + suffix),
                func.coalesce(
                    func.sum(tx.points_delta).filter(visit, condition), 0
                ).label("earned_points" + suffix),
                func.coalesce(
                    -func.sum(tx.points_delta).filter(redeem, condition), 0
                ).label("redeemed_points" + suffix),
                func.count().filter(redeem, condition).label("redemptions" + suffix),
                func.count().filter(reverse, condition).label("reversals" + suffix),
            )
        )
    return (
        *columns,
        func.count(func.distinct(tx.customer_id))
        .filter(current, visit | redeem)
        .label("customers_served"),
        func.max(tx.created_at)
        .filter(current, visit | redeem | reverse)
        .label("last_activity"),
    )


def activity(row, period: Period) -> Activity:
    fields = ("visits", "earned_points", "redeemed_points", "redemptions", "reversals")
    return Activity(
        **{
            name: change(
                int(row[name] or 0),
                int(row[name + "_previous"] or 0) if period.previous else None,
            )
            for name in fields
        },
        program_type=row.get("program_type", ProgramType.POINTS),
        customers_served=row["customers_served"] or 0,
        last_activity=row["last_activity"],
    )


async def activity_totals(
    db: AsyncSession, scope: Scope, period: Period, *, merchants=None
) -> Activity:
    entries = ledger(scope, period, previous=True, merchants=merchants)
    row = (
        (
            await db.execute(
                select(
                    *activity_columns(entries.c, period),
                    literal(report_unit(scope)).label("program_type")
                    if scope.merchant is None
                    else report_unit(scope).label("program_type"),
                ).select_from(entries)
            )
        )
        .mappings()
        .one()
    )
    return activity(row, period)


def purchase_query(entries, period: Period, group=None):
    tx = entries.c
    current, previous = period_predicates(tx.created_at, period)
    keys = (tx.currency,) if group is None else (group, tx.currency)
    return (
        select(
            *keys,
            func.count().filter(current).label("count"),
            func.coalesce(func.sum(tx.purchase_amount).filter(current), 0).label(
                "current"
            ),
            func.coalesce(func.sum(tx.purchase_amount).filter(previous), 0).label(
                "previous"
            ),
            func.count(func.distinct(tx.customer_id))
            .filter(current)
            .label("customers"),
        )
        .where(
            eligible(tx, TransactionType.EARN),
            tx.purchase_amount.is_not(None),
        )
        .group_by(*keys)
        .order_by(*keys)
    )


def purchase(row, period: Period) -> Purchases:
    amount = Decimal(row.current)
    return Purchases(
        currency=row.currency,
        count=row.count,
        total=change(amount, Decimal(row.previous) if period.previous else None),
        average_purchase=ratio(amount, row.count, places="0.0001"),
        average_customer_spend=ratio(amount, row.customers, places="0.0001"),
    )


async def purchase_totals(
    db: AsyncSession, scope: Scope, period: Period
) -> list[Purchases]:
    rows = await db.execute(
        purchase_query(
            ledger(
                scope, period, previous=True, effective_kinds=(TransactionType.EARN,)
            ),
            period,
        )
    )
    return [purchase(row, period) for row in rows]


def bucket(timestamp, period: Period):
    return func.date_trunc(period.granularity, timestamp, BUSINESS_ZONE.key)


def series(period: Period, metric: str, points: list[ChartPoint]) -> Series:
    return Series(
        metric=metric,
        granularity=period.granularity,
        truncated=len(points) > CHART_SIZE,
        points=list(reversed(points[:CHART_SIZE])),
    )


async def count_chart(
    db: AsyncSession, query, timestamp, period: Period, metric: str
) -> Series:
    tick = bucket(timestamp, period)
    rows = await db.execute(
        query.with_only_columns(tick, func.count(), maintain_column_froms=True)
        .group_by(tick)
        .order_by(tick.desc())
        .limit(CHART_SIZE + 1)
    )
    return series(
        period,
        metric,
        [ChartPoint(bucket=tick_at, value=count) for tick_at, count in rows],
    )


async def activity_chart(
    db: AsyncSession,
    scope: Scope,
    period: Period,
    *,
    include_transaction_counts: bool = False,
) -> list[Series]:
    tx = ledger(scope, period).c
    tick = bucket(tx.created_at, period)
    visit, redeem = (
        eligible(tx, TransactionType.EARN),
        eligible(tx, TransactionType.REDEEM),
    )
    statement = select(
        tick.label("bucket"),
        func.count().filter(visit).label("visits"),
        func.coalesce(func.sum(tx.points_delta).filter(visit), 0).label(
            "earned_points"
        ),
        func.coalesce(-func.sum(tx.points_delta).filter(redeem), 0).label(
            "redeemed_points"
        ),
        func.count().filter(redeem).label("redemptions"),
    )
    metrics = ["visits", "earned_points", "redeemed_points", "redemptions"]
    if include_transaction_counts:
        for kind in TransactionType:
            metric = f"transactions_{kind.value.lower()}"
            metrics.append(metric)
            statement = statement.add_columns(
                func.count().filter(tx.transaction_type == kind).label(metric)
            )
    else:
        statement = statement.where(visit | redeem)
    rows = (
        (
            await db.execute(
                statement.group_by(tick).order_by(tick.desc()).limit(CHART_SIZE + 1)
            )
        )
        .mappings()
        .all()
    )
    return [
        series(
            period,
            metric,
            [ChartPoint(bucket=row["bucket"], value=int(row[metric])) for row in rows],
        )
        for metric in metrics
    ]


async def purchase_report(
    db: AsyncSession, scope: Scope, period: Period
) -> tuple[list[Purchases], Series]:
    tx = ledger(scope, period, previous=True, effective_kinds=(TransactionType.EARN,)).c
    current, previous = period_predicates(tx.created_at, period)
    tick = case((current, bucket(tx.created_at, period)))
    total = func.grouping(tick) == 1
    aggregates = (
        select(
            total.label("is_total"),
            tick.label("bucket"),
            tx.currency,
            func.count().filter(current).label("count"),
            func.coalesce(func.sum(tx.purchase_amount).filter(current), 0).label(
                "current"
            ),
            func.coalesce(func.sum(tx.purchase_amount).filter(previous), 0).label(
                "previous"
            ),
            func.count(func.distinct(tx.customer_id))
            .filter(current)
            .label("customers"),
        )
        .where(tx.purchase_amount.is_not(None))
        .group_by(
            func.grouping_sets(tuple_(tx.currency), tuple_(tick, tx.currency)),
        )
        .having(total | tick.is_not(None))
        .cte("purchase_aggregates")
    )
    a = aggregates.c
    totals = select(aggregates).where(a.is_total)
    chart = (
        select(aggregates)
        .where(~a.is_total)
        .order_by(a.bucket.desc(), a.currency.desc())
        .limit(CHART_SIZE + 1)
    )
    result = union_all(totals, chart).subquery()
    rows = await db.execute(
        select(result).order_by(
            result.c.is_total.desc(), result.c.bucket.desc(), result.c.currency.desc()
        )
    )
    purchases, points = [], []
    for row in rows:
        if row.is_total:
            purchases.append(purchase(row, period))
        else:
            points.append(
                ChartPoint(bucket=row.bucket, currency=row.currency, value=row.current)
            )
    return sorted(purchases, key=lambda item: item.currency), series(
        period, "recorded_purchases", points
    )


async def activity_clock(
    db: AsyncSession, scope: Scope, period: Period
) -> tuple[list[ActivityBucket], list[ActivityBucket]]:
    tx = ledger(scope, period).c
    local = func.timezone(BUSINESS_ZONE.key, tx.created_at)
    weekday, hour = func.extract("isodow", local), func.extract("hour", local)
    visit, redeem = (
        eligible(tx, TransactionType.EARN),
        eligible(tx, TransactionType.REDEEM),
    )
    rows = await db.execute(
        select(weekday, hour, func.count().filter(visit), func.count().filter(redeem))
        .where(visit | redeem)
        .group_by(func.grouping_sets(tuple_(weekday), tuple_(hour)))
    )
    weekdays, hours = [], []
    for day, time, visits, redemptions in rows:
        target, key = (weekdays, day) if day is not None else (hours, time)
        target.append(
            ActivityBucket(bucket=int(key), visits=visits, redemptions=redemptions)
        )
    return sorted(weekdays, key=lambda item: item.bucket), sorted(
        hours, key=lambda item: item.bucket
    )

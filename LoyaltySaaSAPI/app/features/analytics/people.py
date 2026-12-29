from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.analytics import merchant, metrics as m
from app.features.analytics.period import Period
from app.features.analytics.schema import (
    EmployeeOverview,
    Leaderboard,
    LeaderboardFilters,
    Rank,
)
from app.features.audit.model import AuditLog
from app.features.authorization.registry import (
    CUSTOMERS_CREATE,
    LOYALTY_EARN,
    LOYALTY_TRANSACTIONS_VIEW,
    REWARDS_REDEEM,
)
from app.features.customers.model import Customer
from app.features.loyalty.model import TransactionType
from app.features.users.model import EMPLOYEE_ROLE, User


async def leaderboard(
    db: AsyncSession,
    scope: m.Scope,
    period: Period,
    filters: LeaderboardFilters,
    *,
    self_id=None,
) -> Leaderboard:
    roster = [User.merchant_id == scope.merchant, User.role_id == EMPLOYEE_ROLE]
    if self_id is not None:
        roster.append(User.branch_id == scope.branch)
    employees = select(User.id).where(*roster)
    if filters.metric == "visits":
        t = m.ledger(scope, period).c
        achievements = (
            select(t.actor_user_id.label("actor"), func.count().label("score"))
            .where(
                m.eligible(t, TransactionType.EARN),
                t.actor_user_id.in_(employees),
            )
            .group_by(t.actor_user_id)
            .subquery()
        )
    else:
        audit = merchant.credited_registrations(scope, period).where(
            *period.current.contains(Customer.created_at),
            AuditLog.actor_user_id.in_(employees),
        )
        achievements = (
            audit.with_only_columns(
                AuditLog.actor_user_id.label("actor"),
                func.count(func.distinct(Customer.id)).label("score"),
                maintain_column_froms=True,
            )
            .group_by(AuditLog.actor_user_id)
            .subquery()
        )
    score = func.coalesce(achievements.c.score, 0)
    query = (
        select(
            User.id,
            User.full_name.label("name"),
            score.label("count"),
            func.rank().over(order_by=score.desc()).label("rank"),
            func.row_number()
            .over(order_by=(score.desc(), func.lower(User.full_name), User.id))
            .label("position"),
        )
        .outerjoin(
            achievements,
            achievements.c.actor == User.id,
        )
        .where(*roster)
    )
    if scope.branch is not None and self_id is None:
        query = query.where(
            or_(User.branch_id == scope.branch, achievements.c.actor.is_not(None))
        )
    ranking = query.subquery()
    predicates = [ranking.c.position <= filters.limit]
    if self_id is not None:
        predicates.append(ranking.c.id == self_id)
    rows = await db.execute(
        select(ranking).where(or_(*predicates)).order_by(ranking.c.position)
    )
    leaders, own = [], None
    for row in rows:
        item = Rank(
            name=row.name, rank=row.rank, count=row.count, is_me=row.id == self_id
        )
        if row.position <= filters.limit:
            leaders.append(item)
        if item.is_me:
            own = item
    return Leaderboard(
        period=period,
        merchant_id=scope.merchant,
        branch_id=scope.branch,
        metric=filters.metric,
        leaders=leaders,
        own_rank=own,
    )


async def personal(
    db: AsyncSession, scope: m.Scope, period: Period, permissions: set[str], limit: int
) -> EmployeeOverview:
    can_register = CUSTOMERS_CREATE in permissions
    history = LOYALTY_TRANSACTIONS_VIEW in permissions
    earnings = history or LOYALTY_EARN in permissions
    redemption = history or REWARDS_REDEEM in permissions
    stats = (
        await m.activity_totals(db, scope, period.model_copy(update={"previous": None}))
        if earnings or redemption
        else None
    )
    added = None
    if can_register:
        added = await db.scalar(
            merchant.credited_registrations(scope, period)
            .with_only_columns(
                func.count(func.distinct(Customer.id)),
                maintain_column_froms=True,
            )
            .where(*period.current.contains(Customer.created_at))
        )
    recent = await merchant.recent(
        db,
        scope,
        period,
        limit,
        registrations_visible=can_register,
        transactions_visible=history,
    )
    return EmployeeOverview(
        period=period,
        merchant_id=scope.merchant,
        branch_id=scope.branch,
        employee_id=scope.employee,
        registrations=added,
        program_type=stats.program_type if stats else None,
        visits=stats.visits.current if earnings else None,
        earned_points=stats.earned_points.current if earnings else None,
        redeemed_points=stats.redeemed_points.current if redemption else None,
        redemptions=stats.redemptions.current if redemption else None,
        transactions=(
            stats.visits.current + stats.redemptions.current + stats.reversals.current
        )
        if history
        else None,
        recent=recent,
    )

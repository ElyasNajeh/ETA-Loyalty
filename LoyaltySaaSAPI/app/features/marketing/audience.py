"""SQL audience predicates shared by the preview and the existing campaign worker."""

from calendar import monthrange
from datetime import date, datetime, time, timedelta
from uuid import UUID

from sqlalchemy import and_, case, extract, func, or_, select
from sqlalchemy.orm import aliased

from app.core.business_time import BUSINESS_ZONE
from app.features.customers.model import Customer
from app.features.loyalty.model import (
    CustomerBranchBalance,
    LoyaltySettings,
    LoyaltyTransaction,
    TransactionType,
)
from app.features.marketing.schema import AudienceFilters
from app.features.rewards.model import Reward


def birthday_span(today: date, filters: AudienceFilters) -> tuple[date, date]:
    if filters.birthday == "THIS_WEEK":
        first = today - timedelta(days=today.weekday())
        return first, first + timedelta(days=6)
    if filters.birthday == "THIS_MONTH":
        return today.replace(day=1), today.replace(
            day=monthrange(today.year, today.month)[1]
        )
    if filters.upcoming_days is not None:
        days = min(filters.upcoming_days - 1, (date.max - today).days)
        return today, today + timedelta(days=days)
    return today, today


def birthday_predicate(today: date, filters: AudienceFilters):
    first, last = birthday_span(today, filters)
    # Use actual calendar dates. Feb 29 recurs on Feb 29 in leap years.
    # Split each calendar-year interval so a non-leap interval excludes Feb 29.
    month_day = extract("month", Customer.date_of_birth) * 100 + extract(
        "day", Customer.date_of_birth
    )
    intervals = []
    for year in range(first.year, last.year + 1):
        start = max(first, date(year, 1, 1))
        end = min(last, date(year, 12, 31))
        inside = month_day.between(
            start.month * 100 + start.day, end.month * 100 + end.day
        )
        intervals.append(
            inside & (month_day != 229) if monthrange(year, 2)[1] == 28 else inside
        )
    return or_(*intervals)


def _business_start(value: date) -> datetime:
    return datetime.combine(value, time.min, BUSINESS_ZONE)


def effective_activity(tenant, *, visits: bool = False):
    transaction = LoyaltyTransaction
    reversal = aliased(LoyaltyTransaction)
    query = select(transaction.created_at).where(
        transaction.merchant_id == tenant,
        transaction.customer_id == Customer.id,
        transaction.transaction_type == TransactionType.EARN
        if visits
        else transaction.transaction_type.in_(
            (TransactionType.EARN, TransactionType.REDEEM)
        ),
        ~select(reversal.id)
        .where(
            reversal.merchant_id == transaction.merchant_id,
            reversal.reversed_transaction_id == transaction.id,
        )
        .exists(),
    )
    return query.correlate(Customer)


def criteria(tenant: UUID, filters: AudienceFilters, instant: datetime):
    rules = []
    if filters.branch_ids:
        rules.append(Customer.registration_branch_id.in_(filters.branch_ids))
    if filters.registered_from:
        rules.append(Customer.created_at >= _business_start(filters.registered_from))
    if filters.registered_to and filters.registered_to != date.max:
        rules.append(
            Customer.created_at
            < _business_start(filters.registered_to + timedelta(days=1))
        )
    if filters.activity_from:
        rules.append(
            effective_activity(tenant)
            .where(
                LoyaltyTransaction.created_at >= _business_start(filters.activity_from),
            )
            .exists()
        )
    if filters.inactive_since:
        cutoff = _business_start(filters.inactive_since)
        rules.extend(
            [
                Customer.created_at < cutoff,
                ~effective_activity(tenant)
                .where(
                    LoyaltyTransaction.created_at >= cutoff,
                )
                .exists(),
            ]
        )
    if filters.minimum_visits is not None:
        visits = effective_activity(tenant, visits=True).with_only_columns(
            func.count(LoyaltyTransaction.id)
        )
        if filters.activity_from:
            visits = visits.where(
                LoyaltyTransaction.created_at >= _business_start(filters.activity_from)
            )
        rules.append(visits.scalar_subquery() >= filters.minimum_visits)
    if filters.minimum_points is not None:
        rules.append(Customer.points_balance >= filters.minimum_points)
    if filters.eligible_reward_id:
        branch_balance = (
            select(CustomerBranchBalance.points_balance)
            .where(
                CustomerBranchBalance.merchant_id == tenant,
                CustomerBranchBalance.customer_id == Customer.id,
                CustomerBranchBalance.branch_id == Customer.registration_branch_id,
            )
            .correlate(Customer)
            .scalar_subquery()
        )
        available = case(
            (LoyaltySettings.allow_cross_branch_redemption, Customer.points_balance),
            else_=func.coalesce(branch_balance, 0),
        )
        rules.append(
            select(Reward.id)
            .join(LoyaltySettings, LoyaltySettings.merchant_id == Reward.merchant_id)
            .where(
                Reward.merchant_id == tenant,
                Reward.id == filters.eligible_reward_id,
                Reward.is_active,
                Reward.program_type == LoyaltySettings.program_type,
                Reward.points_required <= available,
            )
            .correlate(Customer)
            .exists()
        )
    if filters.birthday:
        rules.append(
            birthday_predicate(instant.astimezone(BUSINESS_ZONE).date(), filters)
        )
    return and_(*rules) if rules else None

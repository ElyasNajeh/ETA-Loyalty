from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import DateTime, cast, exists, func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.subscriptions.model import CoveredBranch, Subscription


def period_range():
    return func.tstzrange(
        Subscription.starts_at, Subscription.expires_at, literal_column("'[)'")
    )


def valid_at(instant):
    return period_range().bool_op("@>")(cast(instant, DateTime(timezone=True)))


def coverage_query(merchant_id, branch_id=None, *, instant=None):
    if instant is None:
        instant = func.statement_timestamp()
    query = select(Subscription.id).where(
        Subscription.merchant_id == merchant_id, valid_at(instant)
    )
    if branch_id is not None:
        query = query.where(
            select(CoveredBranch.branch_id)
            .where(
                CoveredBranch.subscription_id == Subscription.id,
                CoveredBranch.branch_id == branch_id,
            )
            .correlate_except(CoveredBranch)
            .exists()
        )
    return query.correlate_except(Subscription)


def covered(merchant_id, branch_id=None):
    return coverage_query(merchant_id, branch_id).exists()


def continuously_covered(merchant_id, since, branch_id=None):
    now = func.statement_timestamp()
    interval = func.tstzrange(since, now, literal_column("'[]'"))
    query = (
        select(
            func.coalesce(func.range_agg(period_range()).bool_op("@>")(interval), False)
        )
        .select_from(Subscription)
        .where(
            Subscription.merchant_id == merchant_id,
            Subscription.expires_at > since,
            Subscription.starts_at <= now,
        )
    )
    if branch_id is not None:
        query = query.join(
            CoveredBranch, CoveredBranch.subscription_id == Subscription.id
        ).where(CoveredBranch.branch_id == branch_id)
    return query.correlate_except(Subscription, CoveredBranch).scalar_subquery()


class SubscriptionRule(HTTPException):
    def __init__(self, code: str, message: str, *, status: int = 409):
        super().__init__(status, {"code": code, "message": message})


async def require_coverage(
    db: AsyncSession, merchant_id: UUID, branch_id: UUID | None = None
) -> None:
    # Call after acquiring the existing scope locks so waiting cannot extend validity.
    if (
        await db.scalar(
            coverage_query(merchant_id, branch_id, instant=func.statement_timestamp())
        )
        is not None
    ):
        return
    now = func.statement_timestamp()
    current, started = (
        await db.execute(
            select(
                covered(merchant_id),
                exists().where(
                    Subscription.merchant_id == merchant_id,
                    Subscription.starts_at <= now,
                ),
            )
        )
    ).one()
    if current and branch_id is not None:
        raise SubscriptionRule(
            "BRANCH_NOT_COVERED",
            "This branch requires subscription coverage.",
            status=403,
        )
    if started and not current:
        raise SubscriptionRule(
            "SUBSCRIPTION_EXPIRED",
            "Merchant subscription coverage has expired.",
            status=403,
        )
    if not current:
        raise SubscriptionRule(
            "SUBSCRIPTION_REQUIRED",
            "An active merchant subscription is required.",
            status=403,
        )

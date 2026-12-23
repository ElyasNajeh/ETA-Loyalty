from collections import defaultdict
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import Select, and_, distinct, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.features.loyalty.balances import show_allocations, transaction_allocations
from app.features.loyalty.model import LoyaltyTransaction, LoyaltyTransactionAllocation, TransactionType
from app.features.loyalty.schema import (
    LoyaltyStatistics, PurchaseStatistics, TransactionFilters, TransactionResponse,
)
from app.shared.pagination import PaginatedResponse, paginate


def reverses(reversal, original):
    return (reversal.reversed_transaction_id == original.id) & (reversal.merchant_id == original.merchant_id)


def _scope(merchant_id: UUID, branch_id: UUID | None) -> Select[tuple[LoyaltyTransaction]]:
    query = select(LoyaltyTransaction).where(LoyaltyTransaction.merchant_id == merchant_id)
    if branch_id is not None:
        query = query.where(LoyaltyTransaction.branch_id == branch_id)
    return query


def visible_transactions(merchant_id: UUID, branch_id: UUID | None) -> Select[tuple[LoyaltyTransaction]]:
    query = _scope(merchant_id, branch_id)
    if branch_id is not None:
        original = aliased(LoyaltyTransaction)
        query = query.where(or_(
            LoyaltyTransaction.reversed_transaction_id.is_(None),
            select(original.id).where(and_(
                original.id == LoyaltyTransaction.reversed_transaction_id,
                original.merchant_id == merchant_id, original.branch_id == branch_id,
            )).exists(),
        ))
    return query


async def list_transactions(
    db: AsyncSession, merchant_id: UUID, filters: TransactionFilters, *, branch_id: UUID | None = None,
) -> PaginatedResponse[TransactionResponse]:
    query = visible_transactions(merchant_id, branch_id)
    if filters.branch_id is not None:
        query = query.where(LoyaltyTransaction.branch_id == filters.branch_id)
    if filters.customer_id is not None:
        query = query.where(LoyaltyTransaction.customer_id == filters.customer_id)
    if filters.transaction_type is not None:
        query = query.where(LoyaltyTransaction.transaction_type == filters.transaction_type)
    if filters.created_from is not None:
        query = query.where(LoyaltyTransaction.created_at >= filters.created_from)
    if filters.created_before is not None:
        query = query.where(LoyaltyTransaction.created_at < filters.created_before)
    sort = {"created_at": LoyaltyTransaction.created_at, "points_delta": LoyaltyTransaction.points_delta}[filters.sort_by]
    if filters.sort_direction == "asc":
        query = query.order_by(sort.asc(), LoyaltyTransaction.id.asc())
    else:
        query = query.order_by(sort.desc(), LoyaltyTransaction.id.desc())
    page = await paginate(db, query, TransactionResponse, page=filters.page, page_size=filters.page_size)
    if page.items:
        allocation = LoyaltyTransactionAllocation
        query = select(allocation.transaction_id, allocation.branch_id, allocation.points_delta).where(
            allocation.merchant_id == merchant_id, allocation.transaction_id.in_([item.id for item in page.items]),
        )
        if branch_id is not None:
            query = query.where(allocation.branch_id == branch_id)
        grouped: dict[UUID, dict[UUID, int]] = defaultdict(dict)
        for transaction_id, source_branch, delta in (await db.execute(query)).tuples():
            grouped[transaction_id][source_branch] = delta
        for item in page.items:
            show_allocations(item, grouped[item.id], branch_id)
    return page


async def transaction_detail(
    db: AsyncSession, merchant_id: UUID, transaction_id: UUID, *, branch_id: UUID | None = None,
) -> TransactionResponse:
    transaction = await db.scalar(visible_transactions(merchant_id, branch_id).where(LoyaltyTransaction.id == transaction_id))
    if transaction is None:
        raise HTTPException(404, "Loyalty transaction not found.")
    allocations = await transaction_allocations(db, merchant_id, transaction_id, branch_id=branch_id)
    return show_allocations(TransactionResponse.model_validate(transaction), allocations, branch_id)


async def statistics(
    db: AsyncSession, merchant_id: UUID, *, branch_id: UUID | None = None, customer_id: UUID | None = None,
) -> LoyaltyStatistics:
    reversal = aliased(LoyaltyTransaction)
    effective = _scope(merchant_id, branch_id).where(
        LoyaltyTransaction.transaction_type.in_((TransactionType.EARN, TransactionType.REDEEM)),
        ~select(reversal.id).where(reverses(reversal, LoyaltyTransaction)).exists(),
    )
    if customer_id is not None:
        effective = effective.where(LoyaltyTransaction.customer_id == customer_id)
    entries = effective.with_only_columns(
        LoyaltyTransaction.transaction_type, LoyaltyTransaction.currency, LoyaltyTransaction.branch_id, LoyaltyTransaction.created_at,
        LoyaltyTransaction.points_delta, LoyaltyTransaction.purchase_amount,
    ).subquery()
    rows = (await db.execute(select(
        entries.c.transaction_type,
        entries.c.currency,
        func.count().label("visits"),
        func.max(entries.c.created_at).label("last_visit"),
        func.sum(entries.c.points_delta).label("points"),
        func.count(entries.c.purchase_amount).label("purchases"),
        func.sum(entries.c.purchase_amount).label("total_amount"),
        func.round(func.avg(entries.c.purchase_amount), 4).label("average_amount"),
        func.array_agg(distinct(entries.c.branch_id)).label("branches"),
    ).group_by(entries.c.transaction_type, entries.c.currency).order_by(entries.c.currency))).all()
    earnings = [row for row in rows if row.transaction_type == TransactionType.EARN]
    redemptions = [row for row in rows if row.transaction_type == TransactionType.REDEEM]
    return LoyaltyStatistics(
        last_visit_at=max((row.last_visit for row in earnings), default=None),
        total_visits=sum(row.visits for row in earnings),
        total_effective_earned_points=sum(int(row.points) for row in earnings),
        purchases_by_currency=[PurchaseStatistics(
            currency=row.currency, purchase_count=row.purchases,
            total_amount=row.total_amount, average_amount=row.average_amount,
        ) for row in earnings if row.purchases],
        visited_branch_ids=sorted({branch for row in earnings for branch in row.branches}),
        total_effective_redeemed_points=-sum(int(row.points) for row in redemptions),
        effective_redemption_count=sum(row.visits for row in redemptions),
    )

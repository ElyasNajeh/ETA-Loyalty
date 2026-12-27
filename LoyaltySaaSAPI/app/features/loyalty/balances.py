from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.loyalty.model import (
    CustomerBranchBalance,
    LoyaltyTransactionAllocation,
)
from app.features.loyalty.schema import TransactionAllocation, TransactionResponse


async def branch_balances(
    db: AsyncSession,
    merchant_id: UUID,
    customer_id: UUID,
    *,
    branch_id: UUID | None = None,
) -> dict[UUID, int]:
    query = (
        select(CustomerBranchBalance.branch_id, CustomerBranchBalance.points_balance)
        .where(
            CustomerBranchBalance.merchant_id == merchant_id,
            CustomerBranchBalance.customer_id == customer_id,
        )
        .order_by(CustomerBranchBalance.branch_id)
    )
    if branch_id is not None:
        query = query.where(CustomerBranchBalance.branch_id == branch_id)
    rows = await db.execute(query)
    return dict(rows.tuples().all())


def redeemable_balance(
    total: int, balances: dict[UUID, int], branch_id: UUID, cross_branch: bool
) -> int:
    return total if cross_branch else balances.get(branch_id, 0)


async def transaction_allocations(
    db: AsyncSession,
    merchant_id: UUID,
    transaction_id: UUID,
    *,
    branch_id: UUID | None = None,
) -> dict[UUID, int]:
    allocation = LoyaltyTransactionAllocation
    query = select(allocation.branch_id, allocation.points_delta).where(
        allocation.merchant_id == merchant_id,
        allocation.transaction_id == transaction_id,
    )
    if branch_id is not None:
        query = query.where(allocation.branch_id == branch_id)
    rows = await db.execute(query)
    return dict(rows.tuples().all())


def show_allocations(
    transaction: TransactionResponse,
    allocations: dict[UUID, int],
    visible_branch: UUID | None,
) -> TransactionResponse:
    transaction.allocations = [
        TransactionAllocation(branch_id=branch_id, points_delta=delta)
        for branch_id, delta in sorted(allocations.items())
        if visible_branch is None or visible_branch == branch_id
    ]
    return transaction

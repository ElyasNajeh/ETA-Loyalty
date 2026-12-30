from collections import defaultdict
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import Select, String, and_, cast, distinct, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.features.branches.model import Branch
from app.features.customers.model import Customer
from app.features.loyalty.balances import show_allocations, transaction_allocations
from app.features.loyalty.model import (
    LoyaltySettings,
    LoyaltyTransaction,
    LoyaltyTransactionAllocation,
    ProgramType,
    TransactionType,
)
from app.features.loyalty.schema import (
    LoyaltyStatistics,
    PurchaseStatistics,
    RecordedPurchases,
    TransactionFilters,
    TransactionResponse,
    TransactionsPage,
    TransactionSummary,
)
from app.features.users.model import User
from app.shared.pagination import paginate


def reverses(reversal, original):
    return (reversal.reversed_transaction_id == original.id) & (
        reversal.merchant_id == original.merchant_id
    )


def _scope(
    merchant_id: UUID, branch_id: UUID | None
) -> Select[tuple[LoyaltyTransaction]]:
    query = select(LoyaltyTransaction).where(
        LoyaltyTransaction.merchant_id == merchant_id
    )
    if branch_id is not None:
        query = query.where(LoyaltyTransaction.branch_id == branch_id)
    return query


def visible_transactions(
    merchant_id: UUID, branch_id: UUID | None
) -> Select[tuple[LoyaltyTransaction]]:
    query = _scope(merchant_id, branch_id)
    if branch_id is not None:
        original = aliased(LoyaltyTransaction)
        query = query.where(
            or_(
                LoyaltyTransaction.reversed_transaction_id.is_(None),
                select(original.id)
                .where(
                    and_(
                        original.id == LoyaltyTransaction.reversed_transaction_id,
                        original.merchant_id == merchant_id,
                        original.branch_id == branch_id,
                    )
                )
                .exists(),
            )
        )
    return query


async def list_transactions(
    db: AsyncSession,
    merchant_id: UUID,
    filters: TransactionFilters,
    *,
    branch_id: UUID | None = None,
) -> TransactionsPage:
    query = visible_transactions(merchant_id, branch_id)
    if filters.branch_id is not None:
        query = query.where(LoyaltyTransaction.branch_id == filters.branch_id)
    if filters.customer_id is not None:
        query = query.where(LoyaltyTransaction.customer_id == filters.customer_id)
    if filters.customer_search:
        query = query.where(
            select(Customer.id)
            .where(
                Customer.id == LoyaltyTransaction.customer_id,
                Customer.merchant_id == merchant_id,
                Customer.full_name.icontains(filters.customer_search, autoescape=True),
            )
            .exists()
        )
    if filters.actor_search:
        query = query.where(
            select(User.id)
            .where(
                User.id == LoyaltyTransaction.actor_user_id,
                User.merchant_id == merchant_id,
                or_(
                    User.full_name.icontains(filters.actor_search, autoescape=True),
                    User.username.icontains(filters.actor_search, autoescape=True),
                ),
            )
            .exists()
        )
    if filters.search:
        if len(filters.search) == 36:
            try:
                query = query.where(LoyaltyTransaction.id == UUID(filters.search))
            except ValueError:
                query = query.where(False)
        else:
            query = query.where(
                cast(LoyaltyTransaction.id, String).startswith(
                    filters.search.lower(), autoescape=True
                )
            )
    if filters.program_type is not None:
        query = query.where(LoyaltyTransaction.program_type == filters.program_type)
    if filters.transaction_type is not None:
        query = query.where(
            LoyaltyTransaction.transaction_type == filters.transaction_type
        )
    if filters.created_from is not None:
        query = query.where(LoyaltyTransaction.created_at >= filters.created_from)
    if filters.created_before is not None:
        query = query.where(LoyaltyTransaction.created_at < filters.created_before)
    query = query.where(*filters.date_predicates(LoyaltyTransaction.created_at))
    summary = None
    if filters.include_summary:
        unit = (
            filters.program_type
            or await db.scalar(
                select(LoyaltySettings.program_type).where(
                    LoyaltySettings.merchant_id == merchant_id
                )
            )
            or ProgramType.POINTS
        )
        summary = await summarize(db, query, unit)
    sort = {
        "created_at": LoyaltyTransaction.created_at,
        "points_delta": LoyaltyTransaction.points_delta,
    }[filters.sort_by]
    if filters.sort_direction == "asc":
        query = query.order_by(sort.asc(), LoyaltyTransaction.id.asc())
    else:
        query = query.order_by(sort.desc(), LoyaltyTransaction.id.desc())
    page = await paginate(
        db, query, TransactionResponse, page=filters.page, page_size=filters.page_size
    )
    if page.items:
        allocation = LoyaltyTransactionAllocation
        query = select(
            allocation.transaction_id, allocation.branch_id, allocation.points_delta
        ).where(
            allocation.merchant_id == merchant_id,
            allocation.transaction_id.in_([item.id for item in page.items]),
        )
        if branch_id is not None:
            query = query.where(allocation.branch_id == branch_id)
        grouped: dict[UUID, dict[UUID, int]] = defaultdict(dict)
        for transaction_id, source_branch, delta in (await db.execute(query)).tuples():
            grouped[transaction_id][source_branch] = delta
        for item in page.items:
            show_allocations(item, grouped[item.id], branch_id)
        if filters.include_labels:
            await add_labels(db, merchant_id, page.items)
        elif filters.include_customer_names:
            names = dict(
                (
                    await db.execute(
                        select(Customer.id, Customer.full_name).where(
                            Customer.merchant_id == merchant_id,
                            Customer.id.in_({item.customer_id for item in page.items}),
                        )
                    )
                )
                .tuples()
                .all()
            )
            for item in page.items:
                item.customer_name = names.get(item.customer_id)
    return TransactionsPage(**page.model_dump(), summary=summary)


async def summarize(
    db: AsyncSession, query: Select[tuple[LoyaltyTransaction]], unit: ProgramType
) -> TransactionSummary:
    tx = (
        query.with_only_columns(
            LoyaltyTransaction.id,
            LoyaltyTransaction.merchant_id,
            LoyaltyTransaction.transaction_type,
            LoyaltyTransaction.points_delta,
            LoyaltyTransaction.program_type,
            LoyaltyTransaction.currency,
            LoyaltyTransaction.purchase_amount,
        )
        .subquery()
        .c
    )
    reversal = aliased(LoyaltyTransaction)
    effective = ~select(reversal.id).where(reverses(reversal, tx)).exists()
    earned, redeemed, net = (
        await db.execute(
            select(
                func.coalesce(
                    func.sum(tx.points_delta).filter(
                        tx.transaction_type == TransactionType.EARN,
                        tx.program_type == unit,
                        effective,
                    ),
                    0,
                ),
                func.coalesce(
                    -func.sum(tx.points_delta).filter(
                        tx.transaction_type == TransactionType.REDEEM,
                        tx.program_type == unit,
                        effective,
                    ),
                    0,
                ),
                func.coalesce(
                    func.sum(tx.points_delta).filter(tx.program_type == unit), 0
                ),
            )
        )
    ).one()
    purchases = await db.execute(
        select(tx.currency, func.sum(tx.purchase_amount))
        .where(
            tx.transaction_type == TransactionType.EARN,
            tx.purchase_amount.is_not(None),
            effective,
        )
        .group_by(tx.currency)
        .order_by(tx.currency)
    )
    return TransactionSummary(
        earned_points=int(earned),
        redeemed_points=int(redeemed),
        net_points=int(net),
        program_type=unit,
        recorded_purchases=[
            RecordedPurchases(currency=currency, total_amount=amount)
            for currency, amount in purchases
        ],
    )


async def add_labels(
    db: AsyncSession, merchant_id: UUID, transactions: list[TransactionResponse]
) -> None:
    tx = LoyaltyTransaction
    rows = await db.execute(
        select(
            tx.id,
            Customer.full_name,
            User.full_name,
            Branch.name,
            Branch.name_ar,
            Branch.name_en,
        )
        .join(
            Customer,
            (Customer.id == tx.customer_id) & (Customer.merchant_id == tx.merchant_id),
        )
        .join(
            Branch, (Branch.id == tx.branch_id) & (Branch.merchant_id == tx.merchant_id)
        )
        .outerjoin(
            User, (User.id == tx.actor_user_id) & (User.merchant_id == tx.merchant_id)
        )
        .where(
            tx.merchant_id == merchant_id, tx.id.in_([row.id for row in transactions])
        )
    )
    labels = {row[0]: row[1:] for row in rows}
    for item in transactions:
        (
            item.customer_name,
            item.actor_name,
            item.branch_name,
            item.branch_name_ar,
            item.branch_name_en,
        ) = labels[item.id]


async def transaction_detail(
    db: AsyncSession,
    merchant_id: UUID,
    transaction_id: UUID,
    *,
    branch_id: UUID | None = None,
) -> TransactionResponse:
    transaction = await db.scalar(
        visible_transactions(merchant_id, branch_id).where(
            LoyaltyTransaction.id == transaction_id
        )
    )
    if transaction is None:
        raise HTTPException(404, "Loyalty transaction not found.")
    allocations = await transaction_allocations(
        db, merchant_id, transaction_id, branch_id=branch_id
    )
    return show_allocations(
        TransactionResponse.model_validate(transaction), allocations, branch_id
    )


async def statistics(
    db: AsyncSession,
    merchant_id: UUID,
    *,
    branch_id: UUID | None = None,
    customer_id: UUID | None = None,
) -> LoyaltyStatistics:
    reversal = aliased(LoyaltyTransaction)
    effective = _scope(merchant_id, branch_id).where(
        LoyaltyTransaction.transaction_type.in_(
            (TransactionType.EARN, TransactionType.REDEEM)
        ),
        ~select(reversal.id).where(reverses(reversal, LoyaltyTransaction)).exists(),
    )
    if customer_id is not None:
        effective = effective.where(LoyaltyTransaction.customer_id == customer_id)
    entries = effective.with_only_columns(
        LoyaltyTransaction.transaction_type,
        LoyaltyTransaction.currency,
        LoyaltyTransaction.branch_id,
        LoyaltyTransaction.created_at,
        LoyaltyTransaction.points_delta,
        LoyaltyTransaction.program_type,
        LoyaltyTransaction.purchase_amount,
    ).subquery()
    unit = (
        select(LoyaltySettings.program_type)
        .where(LoyaltySettings.merchant_id == merchant_id)
        .scalar_subquery()
    )
    rows = (
        await db.execute(
            select(
                entries.c.transaction_type,
                entries.c.currency,
                func.count().label("visits"),
                func.max(entries.c.created_at).label("last_visit"),
                func.coalesce(
                    func.sum(entries.c.points_delta).filter(
                        entries.c.program_type == unit
                    ),
                    0,
                ).label("points"),
                func.count(entries.c.purchase_amount).label("purchases"),
                func.sum(entries.c.purchase_amount).label("total_amount"),
                func.round(func.avg(entries.c.purchase_amount), 4).label(
                    "average_amount"
                ),
                func.array_agg(distinct(entries.c.branch_id)).label("branches"),
            )
            .group_by(entries.c.transaction_type, entries.c.currency)
            .order_by(entries.c.currency)
        )
    ).all()
    earnings = [row for row in rows if row.transaction_type == TransactionType.EARN]
    redemptions = [
        row for row in rows if row.transaction_type == TransactionType.REDEEM
    ]
    return LoyaltyStatistics(
        last_visit_at=max((row.last_visit for row in earnings), default=None),
        total_visits=sum(row.visits for row in earnings),
        total_effective_earned_points=sum(int(row.points) for row in earnings),
        purchases_by_currency=[
            PurchaseStatistics(
                currency=row.currency,
                purchase_count=row.purchases,
                total_amount=row.total_amount,
                average_amount=row.average_amount,
            )
            for row in earnings
            if row.purchases
        ],
        visited_branch_ids=sorted(
            {branch for row in earnings for branch in row.branches}
        ),
        total_effective_redeemed_points=-sum(int(row.points) for row in redemptions),
        effective_redemption_count=sum(row.visits for row in redemptions),
    )

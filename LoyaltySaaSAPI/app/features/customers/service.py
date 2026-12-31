from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import ColumnElement, and_, func, literal, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.audit.service import record
from app.features.auth.dependency import UserSession
from app.features.authorization.registry import (
    CUSTOMERS_CHANGE_STATUS,
    CUSTOMERS_CREATE,
    CUSTOMERS_UPDATE,
)
from app.features.authorization.staff import StaffScope, lock_staff_scope
from app.features.branches.model import Branch
from app.features.branches.service import branch_for_merchant
from app.features.customers.model import Customer, CustomerRecoveryToken
from app.features.customers.phone import normalize_phone
from app.features.customers.schema import (
    CustomerCount,
    CustomerDetail,
    CustomerFilters,
    CustomerListRow,
    CustomerPatch,
    CustomerProximity,
    CustomerProximityUpdate,
    CustomerRegistration,
    CustomerResponse,
    ManualRegistration,
)
from app.features.loyalty import history
from app.features.loyalty.balances import branch_balances, redeemable_balance
from app.features.loyalty.model import LoyaltySettings, TransactionType
from app.features.loyalty.schema import (
    BranchBalance,
    CustomerLoyaltyDetails,
    TransactionFilters,
)
from app.features.merchants.model import Merchant
from app.features.merchants.schema import WorkspaceDisplayName
from app.features.rewards.value import customer_voucher
from app.features.subscriptions.access import require_coverage
from app.features.wallet.proximity import apple_pass_update_state
from app.shared import crud
from app.shared.pagination import PaginatedResponse, paginate


def audit_customer(
    db: AsyncSession,
    customer: Customer,
    action: str,
    staff: StaffScope | None,
    **details,
) -> None:
    record(
        db,
        actor_user_id=staff.user_id if staff else None,
        merchant_id=customer.merchant_id,
        branch_id=staff.branch_id if staff else None,
        action=f"customer.{action}",
        entity_type="customer",
        entity_id=customer.id,
        details=details,
    )


async def register(
    db: AsyncSession,
    merchant_id: UUID,
    branch_id: UUID,
    data: CustomerRegistration,
) -> Customer | None:
    return await db.scalar(
        insert(Customer)
        .values(
            merchant_id=merchant_id,
            registration_branch_id=branch_id,
            full_name=data.full_name,
            phone=data.phone,
            date_of_birth=data.date_of_birth,
        )
        .on_conflict_do_nothing(constraint="uq_customers_merchant_phone")
        .returning(Customer)
    )


async def scoped_customer(
    db: AsyncSession,
    merchant_id: UUID,
    customer_id: UUID,
    *,
    lock: bool = False,
    active_only: bool = False,
) -> Customer:
    query = select(Customer).where(
        Customer.merchant_id == merchant_id, Customer.id == customer_id
    )
    if active_only:
        query = query.where(Customer.is_active.is_(True))
    customer = await db.scalar(query.with_for_update() if lock else query)
    if customer is None:
        raise HTTPException(404, "Customer not found.")
    return customer


def customer_match(search: str) -> ColumnElement[bool]:
    name_matches = Customer.full_name.icontains(search, autoescape=True)
    try:
        phone = normalize_phone(search)
    except ValueError:
        return or_(name_matches, Customer.phone.contains(search, autoescape=True))
    return or_(name_matches, Customer.phone == phone)


async def list_customers(
    db: AsyncSession,
    merchant_id: UUID,
    filters: CustomerFilters,
    *,
    include_balance: bool = True,
    balance_branch_id: UUID | None = None,
    allow_balance_sort: bool = True,
) -> PaginatedResponse[CustomerListRow]:
    customer = Customer.__table__.c
    if filters.sort_by == "points_balance" and (
        not include_balance or not allow_balance_sort
    ):
        raise HTTPException(403, "Insufficient authorization.")
    sort = customer[filters.sort_by]
    ordering = sort.desc() if filters.sort_direction == "desc" else sort.asc()
    query = (
        select(
            customer.id,
            customer.merchant_id,
            customer.full_name,
            customer.phone,
            customer.registration_branch_id,
            (customer.points_balance if include_balance else literal(None)).label(
                "points_balance"
            ),
            (
                customer_voucher(balance_branch_id or filters.registration_branch_id)
                if include_balance
                else literal(None)
            ).label("voucher_balance"),
            customer.is_active,
            customer.created_at,
            customer.updated_at,
            Branch.name.label("branch_name"),
            Branch.name_ar.label("branch_name_ar"),
            Branch.name_en.label("branch_name_en"),
        )
        .join(
            Branch,
            and_(
                Branch.id == customer.registration_branch_id,
                Branch.merchant_id == customer.merchant_id,
            ),
        )
        .where(customer.merchant_id == merchant_id)
        .order_by(ordering, customer.id)
    )
    if filters.is_active is not None:
        query = query.where(Customer.is_active.is_(filters.is_active))
    if filters.registration_branch_id is not None:
        query = query.where(
            Customer.registration_branch_id == filters.registration_branch_id
        )
    if filters.search:
        query = query.where(customer_match(filters.search))
    query = query.where(*filters.date_predicates(customer.created_at))
    return await paginate(
        db,
        query,
        CustomerListRow,
        page=filters.page,
        page_size=filters.page_size,
        use_mappings=True,
    )


async def manual_registration(
    db: AsyncSession, actor: UserSession, data: ManualRegistration
) -> CustomerResponse:
    async with db.begin():
        staff = await lock_staff_scope(db, actor, CUSTOMERS_CREATE)
        if staff.branch_id is not None:
            if (
                data.registration_branch_id is not None
                and data.registration_branch_id != staff.branch_id
            ):
                raise HTTPException(403, "Use your assigned branch for registration.")
            branch_id = staff.branch_id
        else:
            if data.registration_branch_id is None:
                raise HTTPException(422, "Select an active registration branch.")
            branch_id = data.registration_branch_id
            await branch_for_merchant(
                db, staff.merchant_id, branch_id, lock=True, active_only=True
            )
        await require_coverage(db, staff.merchant_id, branch_id)
        customer = await register(db, staff.merchant_id, branch_id, data)
        if customer is None:
            raise HTTPException(409, "A customer already uses this phone number.")
        audit_customer(
            db,
            customer,
            "created",
            staff,
            registration_branch_id=str(branch_id),
        )
    return CustomerResponse.model_validate(customer)


async def revoke_recovery_tokens(
    db: AsyncSession,
    customer: Customer,
    staff: StaffScope,
    *,
    reason: str,
) -> None:
    # Writers hold the customer row lock before touching recovery records.
    result = await db.execute(
        update(CustomerRecoveryToken)
        .where(
            CustomerRecoveryToken.customer_id == customer.id,
            CustomerRecoveryToken.used_at.is_(None),
            CustomerRecoveryToken.revoked_at.is_(None),
        )
        .values(revoked_at=func.clock_timestamp())
    )
    if result.rowcount:
        audit_customer(
            db,
            customer,
            "recovery_revoked",
            staff,
            reason=reason,
            token_count=result.rowcount,
        )


async def update_customer(
    db: AsyncSession,
    actor: UserSession,
    customer_id: UUID,
    data: CustomerPatch,
) -> CustomerResponse:
    try:
        async with db.begin():
            staff = await lock_staff_scope(db, actor, CUSTOMERS_UPDATE)
            customer = await scoped_customer(
                db, staff.merchant_id, customer_id, lock=True
            )
            old_phone, old_name = customer.phone, customer.full_name
            await crud.update(
                db,
                customer,
                data.model_dump(exclude_unset=True),
                allowed_fields={"full_name", "phone"},
            )
            if customer.phone != old_phone:
                await revoke_recovery_tokens(
                    db, customer, staff, reason="phone_changed"
                )
                audit_customer(db, customer, "phone_changed", staff)
            if customer.full_name != old_name:
                audit_customer(db, customer, "name_changed", staff)
    except IntegrityError as exc:
        if (
            getattr(exc.orig, "sqlstate", None) == "23505"
            and getattr(exc.orig.__cause__, "constraint_name", None)
            == "uq_customers_merchant_phone"
        ):
            raise HTTPException(
                409, "A customer already uses this phone number."
            ) from None
        raise
    return CustomerResponse.model_validate(customer)


async def customer_proximity(db: AsyncSession, customer: Customer) -> CustomerProximity:
    return CustomerProximity(
        enabled=customer.proximity_notifications_enabled,
        apple_update=await apple_pass_update_state(
            db, customer.merchant_id, customer.id
        ),
    )


async def change_proximity(
    db: AsyncSession,
    actor: UserSession,
    customer_id: UUID,
    data: CustomerProximityUpdate,
) -> CustomerProximity:
    async with db.begin():
        staff = await lock_staff_scope(
            db, actor, CUSTOMERS_UPDATE, check_coverage=False
        )
        customer = await scoped_customer(db, staff.merchant_id, customer_id, lock=True)
        await require_coverage(db, staff.merchant_id, staff.branch_id)
        if customer.proximity_notifications_enabled != data.enabled:
            # Browser card proofs are versioned by the identity timestamp.
            await db.execute(
                update(Customer)
                .where(
                    Customer.merchant_id == staff.merchant_id,
                    Customer.id == customer.id,
                )
                .values(
                    proximity_notifications_enabled=data.enabled,
                    updated_at=Customer.updated_at,
                )
            )
            # Queue an Apple content revision only. The transaction changes no
            # notification consent, ledger entry, campaign, or Google object.
            await db.execute(
                select(func.wallet_queue_updates(staff.merchant_id, customer.id, True))
            )
            audit_customer(
                db, customer, "proximity_changed", staff, enabled=data.enabled
            )
        return await customer_proximity(db, customer)


async def change_status(
    db: AsyncSession, actor: UserSession, customer_id: UUID, active: bool
) -> CustomerResponse:
    async with db.begin():
        staff = await lock_staff_scope(db, actor, CUSTOMERS_CHANGE_STATUS)
        customer = await scoped_customer(db, staff.merchant_id, customer_id, lock=True)
        if customer.is_active != active:
            await crud.update(
                db, customer, {"is_active": active}, allowed_fields={"is_active"}
            )
            if not active:
                await revoke_recovery_tokens(
                    db, customer, staff, reason="customer_deactivated"
                )
            audit_customer(db, customer, "status_changed", staff, is_active=active)
    return CustomerResponse.model_validate(customer)


async def _support_merchant(db: AsyncSession, merchant_id: UUID) -> None:
    if await db.scalar(select(Merchant.id).where(Merchant.id == merchant_id)) is None:
        raise HTTPException(404, "Merchant not found.")


async def support_list(
    db: AsyncSession,
    actor: UserSession,
    merchant_id: UUID,
    filters: CustomerFilters,
) -> PaginatedResponse[CustomerListRow]:
    async with db.begin():
        await _support_merchant(db, merchant_id)
        result = await list_customers(db, merchant_id, filters)
        record(
            db,
            actor_user_id=actor.profile.id,
            merchant_id=merchant_id,
            branch_id=None,
            action="customer.support_list",
            entity_type="merchant",
            entity_id=merchant_id,
            details={
                "page": filters.page,
                "page_size": filters.page_size,
                "returned": len(result.items),
            },
        )
    return result


async def customer_detail(
    db: AsyncSession,
    merchant_id: UUID,
    customer_id: UUID,
    *,
    include_loyalty: bool,
    branch_id: UUID | None = None,
    page: int = 1,
    page_size: int = 20,
    reveal_code: bool = False,
    support_actor_id: UUID | None = None,
    redemption_branch_id: UUID | None = None,
    redemption_page: int = 1,
    redemption_page_size: int = 20,
    include_history: bool = True,
    include_balance: bool = False,
    include_proximity: bool = False,
) -> CustomerDetail:
    async with db.begin():
        if include_loyalty:
            # Read the stored balance, statistics, and both pagination queries in one snapshot.
            await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
        customer = await scoped_customer(db, merchant_id, customer_id)
        result = CustomerDetail(
            **CustomerResponse.model_validate(customer).model_dump(),
            date_of_birth=customer.date_of_birth,
            proximity=await customer_proximity(db, customer)
            if include_proximity
            else None,
        )
        balances = (
            await branch_balances(db, merchant_id, customer_id, branch_id=branch_id)
            if include_loyalty
            else {}
        )
        if include_balance:
            if branch_id is not None and redemption_branch_id not in (None, branch_id):
                raise HTTPException(
                    403, "Use your assigned branch for redemption balances."
                )
            from app.features.rewards.schema import VoucherBalance

            amount = await db.scalar(
                select(
                    customer_voucher(
                        branch_id or redemption_branch_id,
                        branch_points=balances.get(
                            branch_id
                            or redemption_branch_id
                            or customer.registration_branch_id,
                            0,
                        )
                        if include_loyalty
                        else None,
                    )
                )
                .select_from(Customer)
                .where(Customer.id == customer_id, Customer.merchant_id == merchant_id)
            )
            result.points_balance = customer.points_balance
            result.voucher_balance = (
                VoucherBalance.model_validate(amount) if amount else None
            )
        if not include_history:
            names = (
                await db.execute(
                    select(
                        Branch.id, Branch.name, Branch.name_ar, Branch.name_en
                    ).where(
                        Branch.merchant_id == merchant_id,
                        Branch.id.in_({customer.registration_branch_id, *balances}),
                    )
                )
            ).mappings()
            result.branch_names = {
                row["id"]: WorkspaceDisplayName.model_validate(row) for row in names
            }
        if reveal_code:
            result.loyalty_code = customer.loyalty_code
        if include_loyalty:
            if branch_id is not None and redemption_branch_id not in (None, branch_id):
                raise HTTPException(
                    403, "Use your assigned branch for redemption balances."
                )
            applicable_branch = branch_id or redemption_branch_id
            if redemption_branch_id is not None and branch_id is None:
                await branch_for_merchant(
                    db, merchant_id, redemption_branch_id, active_only=True
                )
            available = None
            if applicable_branch is not None:
                cross_branch, merchant_active = (
                    await db.execute(
                        select(
                            LoyaltySettings.allow_cross_branch_redemption,
                            Merchant.is_active,
                        )
                        .join(Merchant, Merchant.id == LoyaltySettings.merchant_id)
                        .where(
                            LoyaltySettings.merchant_id == merchant_id,
                        )
                    )
                ).one()
                available = redeemable_balance(
                    customer.points_balance, balances, applicable_branch, cross_branch
                )
                if not customer.is_active or not merchant_active:
                    available = 0
            stats = await history.statistics(
                db, merchant_id, branch_id=branch_id, customer_id=customer_id
            )
            transactions = PaginatedResponse(
                items=[], total=0, page=page, page_size=page_size, total_pages=0
            )
            redemption_entries = PaginatedResponse(
                items=[],
                total=0,
                page=redemption_page,
                page_size=redemption_page_size,
                total_pages=0,
            )
            if include_history:
                transactions = await history.list_transactions(
                    db,
                    merchant_id,
                    TransactionFilters(
                        customer_id=customer_id,
                        page=page,
                        page_size=page_size,
                    ),
                    branch_id=branch_id,
                )
                redemption_entries = await history.list_transactions(
                    db,
                    merchant_id,
                    TransactionFilters(
                        customer_id=customer_id,
                        transaction_type=TransactionType.REDEEM,
                        page=redemption_page,
                        page_size=redemption_page_size,
                    ),
                    branch_id=branch_id,
                )
            result.loyalty = CustomerLoyaltyDetails(
                **stats.model_dump(),
                points_balance=customer.points_balance,
                history=transactions,
                redemption_history=redemption_entries,
                redemption_branch_id=applicable_branch,
                redeemable_balance=available,
                branch_balances=[
                    BranchBalance(branch_id=source, points_balance=points)
                    for source, points in balances.items()
                ],
            )
        if support_actor_id is not None:
            record(
                db,
                actor_user_id=support_actor_id,
                merchant_id=merchant_id,
                branch_id=None,
                action="customer.support_view",
                entity_type="customer",
                entity_id=customer_id,
                details={
                    "loyalty_history_page": page,
                    "loyalty_history_page_size": page_size,
                },
            )
    return result


async def support_count(
    db: AsyncSession,
    actor: UserSession,
    merchant_id: UUID,
    branch_id: UUID | None,
) -> CustomerCount:
    async with db.begin():
        await _support_merchant(db, merchant_id)
        query = (
            select(func.count())
            .select_from(Customer)
            .where(Customer.merchant_id == merchant_id)
        )
        if branch_id is not None:
            if (
                await db.scalar(
                    select(Branch.id).where(
                        Branch.id == branch_id, Branch.merchant_id == merchant_id
                    )
                )
                is None
            ):
                raise HTTPException(404, "Branch not found.")
            query = query.where(Customer.registration_branch_id == branch_id)
        total = await db.scalar(query) or 0
        record(
            db,
            actor_user_id=actor.profile.id,
            merchant_id=merchant_id,
            branch_id=None,
            action="customer.support_count",
            entity_type="branch" if branch_id else "merchant",
            entity_id=branch_id or merchant_id,
            details={},
        )
    return CustomerCount(
        merchant_id=merchant_id, registration_branch_id=branch_id, total=total
    )

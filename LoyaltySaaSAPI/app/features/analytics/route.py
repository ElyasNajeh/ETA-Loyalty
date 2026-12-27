import asyncio
from contextlib import AbstractAsyncContextManager
from contextlib import asynccontextmanager, nullcontext
from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select, text
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import DB
from app.features.analytics import admin, dashboard, integrations, merchant, people
from app.features.analytics.metrics import Scope
from app.features.analytics.period import resolve
from app.features.analytics.schema import (
    AdminFilters,
    AdminMerchantFilters,
    AdminMerchants,
    AdminOverview,
    AdminRecentFilters,
    AdminWalletFilters,
    BranchFilters,
    CustomerFilters,
    CustomersReport,
    DashboardCoverage,
    DashboardFilters,
    DashboardFinance,
    DashboardUsage,
    EmployeeOverview,
    Leaderboard,
    LeaderboardFilters,
    LoyaltyFilters,
    LoyaltyReport,
    MarketingFilters,
    MarketingOverview,
    MerchantDashboard,
    MerchantDashboardFilters,
    MerchantFilters,
    MerchantOverview,
    PerformanceFilters,
    PerformanceReport,
    RecentFilters,
    RecentReport,
    WalletOverview,
)
from app.features.audit.service import record
from app.features.auth.dependency import UserSession
from app.features.authorization.dependency import (
    MerchantOwner,
    PlatformAdmin,
    merchant_scope,
    require_roles,
)
from app.features.authorization.registry import (
    CUSTOMERS_CREATE,
    LOYALTY_EARN,
    LOYALTY_TRANSACTIONS_VIEW,
    RoleName,
)
from app.features.branches.model import Branch
from app.features.merchants.model import Merchant
from app.features.users.model import EMPLOYEE_ROLE, User

router = APIRouter(prefix="/analytics", tags=["Analytics"])
Employee = Annotated[UserSession, Depends(require_roles(RoleName.EMPLOYEE))]


@asynccontextmanager
async def snapshot(
    db: AsyncSession, *, slot: AbstractAsyncContextManager | None = None
):
    try:
        admission = slot if slot is not None else nullcontext()
        async with asyncio.timeout(8), admission, db.begin():
            await db.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            yield datetime.now(timezone.utc)
    except (TimeoutError, PoolTimeout):
        raise HTTPException(
            503,
            {
                "code": "ANALYTICS_TIMEOUT",
                "message": "The report timed out. Try a shorter period.",
            },
        ) from None


async def owner_scope(
    db: AsyncSession,
    owner: UserSession,
    branch: UUID | None,
    employee: UUID | None = None,
) -> Scope:
    tenant = merchant_scope(owner)
    if (
        branch is not None
        and await db.scalar(
            select(Branch.id).where(Branch.merchant_id == tenant, Branch.id == branch)
        )
        is None
    ):
        raise HTTPException(404, "Branch not found.")
    if (
        employee is not None
        and await db.scalar(
            select(User.id).where(
                User.merchant_id == tenant,
                User.id == employee,
                User.role_id == EMPLOYEE_ROLE,
            )
        )
        is None
    ):
        raise HTTPException(404, "Employee not found.")
    return Scope(tenant, branch, employee)


def employee_scope(
    employee: UserSession, branch: UUID | None, *, personal: bool
) -> Scope:
    assigned = employee.profile.branch_id
    if assigned is None or branch not in (None, assigned):
        raise HTTPException(404, "Branch not found.")
    return Scope(
        merchant_scope(employee), assigned, employee.profile.id if personal else None
    )


async def check_merchant(db: AsyncSession, merchant_id: UUID | None) -> None:
    if (
        merchant_id is not None
        and await db.scalar(select(Merchant.id).where(Merchant.id == merchant_id))
        is None
    ):
        raise HTTPException(404, "Merchant not found.")


async def audit_financial_read(
    db: AsyncSession, actor: UserSession, tenant: UUID | None, action: str
) -> None:
    async with db.begin():
        record(
            db,
            actor_user_id=actor.profile.id,
            merchant_id=tenant,
            branch_id=None,
            action=action,
            entity_type="platform_analytics",
            entity_id=tenant or UUID(int=1),
            details={},
        )


@router.get("/admin/overview")
async def admin_overview(
    filters: Annotated[AdminFilters, Query()], actor: PlatformAdmin, db: DB
) -> AdminOverview:
    async with snapshot(db) as now:
        await check_merchant(db, filters.merchant_id)
        return await admin.overview(db, filters, resolve(filters, now))


@router.get("/admin/dashboard/finance")
async def dashboard_finance(
    filters: Annotated[DashboardFilters, Query()], actor: PlatformAdmin, db: DB
) -> DashboardFinance:
    async with snapshot(db) as now:
        result = await dashboard.finance(db, resolve(filters, now))
    await audit_financial_read(db, actor, None, "analytics.subscription_finance_viewed")
    return result


@router.get("/admin/dashboard/coverage")
async def dashboard_coverage(actor: PlatformAdmin, db: DB) -> DashboardCoverage:
    async with snapshot(db) as now:
        return await dashboard.coverage(db, now)


@router.get("/admin/dashboard/usage")
async def dashboard_usage(
    filters: Annotated[DashboardFilters, Query()], actor: PlatformAdmin, db: DB
) -> DashboardUsage:
    async with snapshot(db) as now:
        return await dashboard.usage(db, resolve(filters, now))


@router.get("/admin/merchants")
async def admin_merchants(
    filters: Annotated[AdminMerchantFilters, Query()], actor: PlatformAdmin, db: DB
) -> AdminMerchants:
    async with snapshot(db) as now:
        await check_merchant(db, filters.merchant_id)
        result = await admin.merchants(db, filters, resolve(filters, now))
    await audit_financial_read(
        db, actor, filters.merchant_id, "analytics.subscription_finance_viewed"
    )
    return result


@router.get("/admin/wallet")
async def admin_wallet(
    filters: Annotated[AdminWalletFilters, Query()], actor: PlatformAdmin, db: DB
) -> WalletOverview:
    async with snapshot(db):
        await check_merchant(db, filters.merchant_id)
        return await integrations.wallet(db, filters.merchant_id)


@router.get("/admin/recent")
async def admin_recent(
    filters: Annotated[AdminRecentFilters, Query()], actor: PlatformAdmin, db: DB
) -> RecentReport:
    async with snapshot(db) as now:
        await check_merchant(db, filters.merchant_id)
        period = resolve(filters, now)
        items = await admin.recent(db, filters, period, filters.limit)
    await audit_financial_read(
        db, actor, filters.merchant_id, "analytics.subscription_activity_viewed"
    )
    return RecentReport(period=period, merchant_id=filters.merchant_id, items=items)


@router.get("/merchant/overview")
async def merchant_overview(
    filters: Annotated[MerchantFilters, Query()], owner: MerchantOwner, db: DB
) -> MerchantOverview:
    async with snapshot(db) as now:
        return await merchant.overview(
            db, await owner_scope(db, owner, filters.branch_id), resolve(filters, now)
        )


@router.get("/merchant/dashboard")
async def merchant_dashboard(
    filters: Annotated[MerchantDashboardFilters, Query()],
    owner: MerchantOwner,
    db: DB,
) -> MerchantDashboard:
    async with snapshot(db) as now:
        return await merchant.dashboard(
            db, await owner_scope(db, owner, filters.branch_id), resolve(filters, now)
        )


@router.get("/merchant/customers")
async def merchant_customers(
    request: Request,
    filters: Annotated[CustomerFilters, Query()],
    owner: MerchantOwner,
    db: DB,
) -> CustomersReport:
    # Lifecycle reports can scan the full visit history. Wait without checking out a connection.
    tenant = merchant_scope(owner)
    async with snapshot(
        db, slot=request.app.state.customer_report_admission.reserve(tenant)
    ) as now:
        return await merchant.customers(
            db,
            await owner_scope(db, owner, filters.branch_id),
            resolve(filters, now),
            filters,
        )


@router.get("/merchant/branches")
async def merchant_branches(
    filters: Annotated[BranchFilters, Query()], owner: MerchantOwner, db: DB
) -> PerformanceReport:
    async with snapshot(db) as now:
        return await merchant.performance(
            db,
            await owner_scope(db, owner, filters.branch_id),
            resolve(filters, now),
            filters,
            employees=False,
        )


@router.get("/merchant/employees")
async def merchant_employees(
    filters: Annotated[PerformanceFilters, Query()], owner: MerchantOwner, db: DB
) -> PerformanceReport:
    async with snapshot(db) as now:
        scope = await owner_scope(db, owner, filters.branch_id, filters.employee_id)
        return await merchant.performance(
            db, scope, resolve(filters, now), filters, employees=True
        )


@router.get("/merchant/leaderboard")
async def merchant_leaderboard(
    filters: Annotated[LeaderboardFilters, Query()], owner: MerchantOwner, db: DB
) -> Leaderboard:
    async with snapshot(db) as now:
        return await people.leaderboard(
            db,
            await owner_scope(db, owner, filters.branch_id),
            resolve(filters, now),
            filters,
        )


@router.get("/merchant/loyalty")
async def merchant_loyalty(
    filters: Annotated[LoyaltyFilters, Query()], owner: MerchantOwner, db: DB
) -> LoyaltyReport:
    async with snapshot(db) as now:
        return await merchant.loyalty(
            db,
            await owner_scope(db, owner, filters.branch_id),
            resolve(filters, now),
            filters,
        )


@router.get("/merchant/wallet")
async def merchant_wallet(
    filters: Annotated[AdminWalletFilters, Query()], owner: MerchantOwner, db: DB
) -> WalletOverview:
    tenant = merchant_scope(owner)
    if filters.merchant_id not in (None, tenant):
        raise HTTPException(404, "Merchant not found.")
    async with snapshot(db):
        return await integrations.wallet(db, tenant)


@router.get("/merchant/marketing")
async def merchant_marketing(
    filters: Annotated[MarketingFilters, Query()], owner: MerchantOwner, db: DB
) -> MarketingOverview:
    async with snapshot(db) as now:
        scope = await owner_scope(db, owner, filters.branch_id)
        return await integrations.marketing(
            db, scope.merchant, resolve(filters, now), filters
        )


@router.get("/merchant/recent")
async def merchant_recent(
    filters: Annotated[RecentFilters, Query()], owner: MerchantOwner, db: DB
) -> RecentReport:
    async with snapshot(db) as now:
        scope = await owner_scope(db, owner, filters.branch_id)
        period = resolve(filters, now)
        return RecentReport(
            period=period,
            merchant_id=scope.merchant,
            branch_id=scope.branch,
            items=await merchant.recent(db, scope, period, filters.limit),
        )


@router.get("/employee/overview")
async def employee_overview(
    filters: Annotated[RecentFilters, Query()], employee: Employee, db: DB
) -> EmployeeOverview:
    scope = employee_scope(employee, filters.branch_id, personal=True)
    async with snapshot(db) as now:
        return await people.personal(
            db,
            scope,
            resolve(filters, now),
            set(employee.profile.permissions),
            filters.limit,
        )


@router.get("/employee/leaderboard")
async def employee_leaderboard(
    filters: Annotated[LeaderboardFilters, Query()], employee: Employee, db: DB
) -> Leaderboard:
    scope = employee_scope(employee, filters.branch_id, personal=False)
    allowed = (
        {CUSTOMERS_CREATE}
        if filters.metric == "registrations"
        else {LOYALTY_EARN, LOYALTY_TRANSACTIONS_VIEW}
    )
    if allowed.isdisjoint(employee.profile.permissions):
        raise HTTPException(403, "Insufficient authorization.")
    async with snapshot(db) as now:
        return await people.leaderboard(
            db, scope, resolve(filters, now), filters, self_id=employee.profile.id
        )

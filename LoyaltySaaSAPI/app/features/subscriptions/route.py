from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.business_time import BUSINESS_ZONE
from app.core.errors import APIError
from app.core.redis import get_redis, limit_request
from app.db.database import DB
from app.features.audit.service import record
from app.features.auth.cookies import require_trusted_origin
from app.features.auth.dependency import UserSession
from app.features.authorization.dependency import (
    MerchantOwner,
    PlatformAdmin,
    merchant_scope,
)
from app.features.authorization.registry import RoleName
from app.features.authorization.staff import lock_owner_merchant, lock_role_session
from app.features.authorization.tenant import lock_merchant
from app.features.branches.service import branch_for_merchant
from app.features.merchants.model import Merchant
from app.features.subscriptions import batch, pricing, reporting, service
from app.features.subscriptions.model import (
    Payment,
    PaymentBatch,
    Plan,
    Subscription,
    SubscriptionStatus,
)
from app.features.subscriptions.receipt import (
    receipt_data,
    receipt_number,
    render_batch_receipt,
    render_receipt,
)
from app.features.subscriptions.schema import (
    AnalyticsFilters,
    BatchPreview,
    BatchRequest,
    BranchCoverage,
    BranchSubscriptionFilters,
    BranchSubscriptionRow,
    BranchSubscriptionWorkspace,
    ConfirmBatch,
    ConfirmedBatch,
    ConfirmedPurchase,
    ConfirmPurchase,
    ConfirmUpgrade,
    CoverageBranch,
    CoverageFilters,
    MerchantSubscriptionFilters,
    MerchantSubscriptionRow,
    NewMerchantPrice,
    OwnerBranchFilters,
    OwnerBranchSubscription,
    PaymentFilters,
    PaymentSummary,
    PaymentView,
    PeriodDetail,
    PeriodFilters,
    PeriodView,
    PlatformPaymentView,
    PurchaseRequest,
    QuoteView,
    SettingsPatch,
    SettingsView,
    SubscriptionAnalytics,
    SubscriptionView,
    SubscriptionWorkspace,
    SubscriptionWorkspaceSummary,
    TrialExtension,
    TrialPreview,
    TrialSelection,
    UpgradeRequest,
)
from app.shared.pagination import PaginatedResponse

WRITE = [Depends(require_trusted_origin)]
platform_router = APIRouter(prefix="/subscriptions", tags=["Platform subscriptions"])
merchant_router = APIRouter(
    prefix="/merchants/{merchant_id}/subscription",
    tags=["Merchant subscription support"],
)
owner_router = APIRouter(prefix="/my/subscription", tags=["My subscription"])
PaymentsQuery = Annotated[PaymentFilters, Query()]
PeriodsQuery = Annotated[PeriodFilters, Query()]


async def _platform(
    db: AsyncSession,
    admin: UserSession,
    merchant_id: UUID | None = None,
    *,
    write: bool = False,
) -> Merchant | None:
    await lock_role_session(db, admin.claims, RoleName.SUPER_ADMIN)
    if merchant_id is not None:
        return await lock_merchant(db, merchant_id, exclusive=write, active_only=False)
    return None


def _audit_read(
    db: AsyncSession,
    admin: UserSession,
    action: str,
    *,
    merchant: UUID | None = None,
    entity: UUID | None = None,
) -> None:
    record(
        db,
        actor_user_id=admin.profile.id,
        merchant_id=merchant,
        branch_id=None,
        action=f"subscription.{action}",
        entity_type="subscription_support",
        entity_id=entity or merchant or UUID(int=1),
        details={},
    )


async def _period(db: AsyncSession, merchant_id: UUID, period_id: UUID) -> PeriodDetail:
    row = await service.scoped_period(db, merchant_id, period_id)
    covered = await reporting.branch_coverage(db, merchant_id, period_id)
    return PeriodDetail(
        **PeriodView.model_validate(row).model_dump(), covered_branches=covered
    )


async def _payment(
    db: AsyncSession, payment_id: UUID, merchant: UUID | None = None
) -> PaymentView:
    query = select(Payment).where(Payment.id == payment_id)
    if merchant is not None:
        query = query.where(Payment.merchant_id == merchant)
    row = await db.scalar(query)
    if row is None:
        raise HTTPException(404, "Subscription payment not found.")
    return PaymentView.model_validate(row)


@platform_router.get("/settings")
async def read_settings(admin: PlatformAdmin, db: DB) -> SettingsView:
    async with db.begin():
        await _platform(db, admin)
        return SettingsView.model_validate(await service.get_settings(db))


@platform_router.patch("/settings", dependencies=WRITE)
async def configure_settings(
    patch: SettingsPatch, admin: PlatformAdmin, db: DB
) -> SettingsView:
    async with db.begin():
        await _platform(db, admin)
        return await service.change_settings(db, admin.profile.id, patch)


@platform_router.post("/price-preview", dependencies=WRITE)
async def new_merchant_price(
    data: NewMerchantPrice, admin: PlatformAdmin, db: DB
) -> QuoteView:
    """Quote a paid first branch for the optional merchant creation activation."""
    async with db.begin():
        await _platform(db, admin)
        return (
            await service.quote_new_merchant(
                db, admin.profile.id, data, now=await service.db_now(db)
            )
        ).view


@platform_router.get("/merchants")
async def merchant_statuses(
    filters: Annotated[MerchantSubscriptionFilters, Query()],
    admin: PlatformAdmin,
    db: DB,
) -> PaginatedResponse[MerchantSubscriptionRow]:
    async with db.begin():
        await _platform(db, admin)
        rows = await reporting.merchant_subscriptions(
            db, filters, await service.db_now(db)
        )
        _audit_read(db, admin, "support_statuses_viewed")
        return rows


@platform_router.get("/periods")
async def platform_history(
    filters: PeriodsQuery, admin: PlatformAdmin, db: DB
) -> PaginatedResponse[PeriodView]:
    async with db.begin():
        await _platform(db, admin, filters.merchant_id)
        rows = await reporting.periods(db, filters)
        _audit_read(db, admin, "support_history_viewed", merchant=filters.merchant_id)
        return rows


@platform_router.get("/summary")
async def merchant_summary(
    admin: PlatformAdmin, db: DB
) -> SubscriptionWorkspaceSummary:
    async with db.begin():
        await _platform(db, admin)
        return await reporting.subscription_summary(db, await service.db_now(db))


@platform_router.get("/branches")
async def branch_subscriptions(
    filters: Annotated[BranchSubscriptionFilters, Query()], admin: PlatformAdmin, db: DB
) -> PaginatedResponse[BranchSubscriptionRow]:
    async with db.begin():
        await _platform(db, admin, filters.merchant_id)
        return await reporting.branch_subscriptions(
            db, filters, await service.db_now(db)
        )


@platform_router.get("/branches/summary")
async def branch_summary(
    filters: Annotated[BranchSubscriptionFilters, Query()], admin: PlatformAdmin, db: DB
) -> SubscriptionWorkspaceSummary:
    async with db.begin():
        await _platform(db, admin, filters.merchant_id)
        return await reporting.branch_summary(db, filters, await service.db_now(db))


@platform_router.get("/payments")
async def platform_payments(
    filters: PaymentsQuery, admin: PlatformAdmin, db: DB
) -> PaginatedResponse[PlatformPaymentView]:
    async with db.begin():
        await _platform(db, admin, filters.merchant_id)
        rows = await reporting.platform_payments(db, filters)
        _audit_read(db, admin, "support_payments_viewed", merchant=filters.merchant_id)
        return rows


@platform_router.get("/payments/summary")
async def platform_payment_summary(
    filters: PaymentsQuery, admin: PlatformAdmin, db: DB
) -> PaymentSummary:
    async with db.begin():
        await _platform(db, admin, filters.merchant_id)
        _audit_read(
            db, admin, "support_payment_summary_viewed", merchant=filters.merchant_id
        )
        return await reporting.payment_summary(db, filters)


@platform_router.get("/payments/{payment_id}")
async def platform_payment(
    payment_id: UUID, admin: PlatformAdmin, db: DB
) -> PaymentView:
    async with db.begin():
        await _platform(db, admin)
        row = await _payment(db, payment_id)
        _audit_read(
            db, admin, "support_payment_viewed", merchant=row.merchant_id, entity=row.id
        )
        return row


@platform_router.get(
    "/payments/{payment_id}/receipt",
    response_class=Response,
    responses={
        200: {
            "content": {
                "application/pdf": {"schema": {"type": "string", "format": "binary"}}
            }
        }
    },
)
async def payment_receipt(
    payment_id: UUID,
    admin: PlatformAdmin,
    db: DB,
    redis: Annotated[Redis, Depends(get_redis)],
) -> Response:
    await limit_request(redis, "subscription-receipt", str(admin.profile.id), 30)
    async with db.begin():
        await _platform(db, admin)
        data = await receipt_data(db, payment_id)
        _audit_read(
            db,
            admin,
            "support_receipt_requested",
            merchant=data[0].merchant_id,
            entity=payment_id,
        )
    try:
        document = await run_in_threadpool(render_receipt, *data)
    except (OSError, KeyError, ValueError, RuntimeError):
        raise APIError(
            503,
            "RECEIPT_UNAVAILABLE",
            "The payment receipt is temporarily unavailable.",
        ) from None
    return Response(
        document,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{receipt_number(payment_id)}.pdf"',
            "Cache-Control": "private, no-store",
        },
    )


@platform_router.get("/batches/{batch_id}")
async def batch_details(batch_id: UUID, admin: PlatformAdmin, db: DB) -> ConfirmedBatch:
    async with db.begin():
        await _platform(db, admin)
        group = await db.get(PaymentBatch, batch_id)
        if group is None:
            raise HTTPException(404, "Payment group not found.")
        _audit_read(
            db,
            admin,
            "support_batch_viewed",
            merchant=group.merchant_id,
            entity=batch_id,
        )
        return await batch.get_result(db, group)


@platform_router.get(
    "/batches/{batch_id}/receipt",
    response_class=Response,
    responses={
        200: {
            "content": {
                "application/pdf": {"schema": {"type": "string", "format": "binary"}}
            }
        }
    },
)
async def batch_receipt(
    batch_id: UUID,
    admin: PlatformAdmin,
    db: DB,
    redis: Annotated[Redis, Depends(get_redis)],
) -> Response:
    await limit_request(redis, "subscription-receipt", str(admin.profile.id), 30)
    async with db.begin():
        await _platform(db, admin)
        group = await db.get(PaymentBatch, batch_id)
        if group is None:
            raise HTTPException(404, "Payment group not found.")
        payments = (
            await db.scalars(
                select(Payment)
                .where(
                    Payment.batch_id == batch_id,
                    Payment.merchant_id == group.merchant_id,
                )
                .order_by(Payment.branch_id)
            )
        ).all()
        allocations = [
            (PaymentView.model_validate(item), item.pricing_snapshot["receipt"])
            for item in payments
        ]
        _audit_read(
            db,
            admin,
            "support_batch_receipt_requested",
            merchant=group.merchant_id,
            entity=batch_id,
        )
    try:
        document = await run_in_threadpool(render_batch_receipt, batch_id, allocations)
    except (OSError, KeyError, ValueError, RuntimeError):
        raise APIError(
            503,
            "RECEIPT_UNAVAILABLE",
            "The payment receipt is temporarily unavailable.",
        ) from None
    return Response(
        document,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{receipt_number(batch_id)}.pdf"',
            "Cache-Control": "private, no-store",
        },
    )


@platform_router.get("/analytics")
async def platform_analytics(
    filters: Annotated[AnalyticsFilters, Query()], admin: PlatformAdmin, db: DB
) -> SubscriptionAnalytics:
    async with db.begin():
        await _platform(db, admin)
        result = await reporting.analytics(db, filters, await service.db_now(db))
        _audit_read(db, admin, "support_analytics_viewed")
        return result


@merchant_router.get("")
async def merchant_status(
    merchant_id: UUID, admin: PlatformAdmin, db: DB
) -> SubscriptionView:
    async with db.begin():
        await _platform(db, admin, merchant_id)
        result = await reporting.detail(db, merchant_id, await service.db_now(db))
        _audit_read(db, admin, "support_detail_viewed", merchant=merchant_id)
        return result


@merchant_router.get("/periods/{period_id}")
async def merchant_period(
    merchant_id: UUID, period_id: UUID, admin: PlatformAdmin, db: DB
) -> PeriodDetail:
    async with db.begin():
        await _platform(db, admin, merchant_id)
        result = await _period(db, merchant_id, period_id)
        _audit_read(
            db, admin, "support_period_viewed", merchant=merchant_id, entity=period_id
        )
        return result


@merchant_router.get("/workspace")
async def merchant_workspace(
    merchant_id: UUID, admin: PlatformAdmin, db: DB
) -> SubscriptionWorkspace:
    async with db.begin():
        await _platform(db, admin, merchant_id)
        now = await service.db_now(db)
        detail = await reporting.detail(db, merchant_id, now, include_branches=False)
        scheduled = await db.scalar(
            select(func.min(Subscription.starts_at)).where(
                Subscription.merchant_id == merchant_id,
                Subscription.starts_at > now,
            )
        )
        return SubscriptionWorkspace(
            **detail.model_dump(exclude={"covered_branches"}),
            purchase_type=await service.purchase_type(db, merchant_id),
            trial_allowed=not scheduled
            and detail.status
            in (SubscriptionStatus.EXPIRED, SubscriptionStatus.INACTIVE),
            extension_allowed=detail.status == SubscriptionStatus.TRIAL
            and detail.period is not None
            and (
                scheduled is None
                or pricing.trial_end(detail.period.expires_at, 1) <= scheduled
            ),
            business_date=now.astimezone(BUSINESS_ZONE).date(),
        )


@merchant_router.get("/branches")
async def workspace_branches(
    merchant_id: UUID,
    filters: Annotated[CoverageFilters, Query()],
    admin: PlatformAdmin,
    db: DB,
) -> PaginatedResponse[CoverageBranch]:
    async with db.begin():
        await _platform(db, admin, merchant_id)
        if filters.period_id is not None:
            await service.scoped_period(db, merchant_id, filters.period_id)
        return await reporting.coverage_branches(db, merchant_id, filters)


@merchant_router.get("/branches/{branch_id}")
async def branch_workspace(
    merchant_id: UUID, branch_id: UUID, admin: PlatformAdmin, db: DB
) -> BranchSubscriptionWorkspace:
    async with db.begin():
        merchant = await _platform(db, admin, merchant_id)
        assert merchant is not None
        branch = await service.resolve_branch(db, merchant_id, branch_id)
        now = await service.db_now(db)
        all_periods = service.branch_periods(merchant_id, branch_id)
        period = await db.scalar(
            all_periods.where(Subscription.starts_at <= now)
            .order_by(Subscription.starts_at.desc(), Subscription.id.desc())
            .limit(1)
        )
        prepaid_starts_at = await db.scalar(
            all_periods.with_only_columns(func.min(Subscription.starts_at)).where(
                Subscription.starts_at > now
            )
        )
        today = now.astimezone(BUSINESS_ZONE).date()
        state = SubscriptionStatus.INACTIVE
        days = reminder = None
        if period is not None:
            if period.expires_at <= now:
                state, days, reminder = SubscriptionStatus.EXPIRED, 0, "EXPIRED"
            else:
                state = (
                    SubscriptionStatus.TRIAL
                    if period.subscription_type == Plan.TRIAL
                    else SubscriptionStatus.ACTIVE
                )
                days = (period.expires_at.astimezone(BUSINESS_ZONE).date() - today).days
                reminder = next(
                    (value for value in (1, 3, 7, 14, 30) if days <= value), None
                )
        extension_allowed = (
            period is not None
            and state == SubscriptionStatus.TRIAL
            and period.branch_count == 1
            and (
                prepaid_starts_at is None
                or pricing.trial_end(period.expires_at, 1) <= prepaid_starts_at
            )
        )
        return BranchSubscriptionWorkspace(
            branch=BranchCoverage.model_validate(branch, from_attributes=True),
            merchant_id=merchant_id,
            merchant_active=merchant.is_active,
            status=state,
            period=PeriodView.model_validate(period) if period else None,
            coverage_ends_at=period.expires_at if period else None,
            remaining_days=days,
            reminder=reminder,
            purchase_type=await service.purchase_type(db, merchant_id, branch_id),
            trial_allowed=period is None and prepaid_starts_at is None,
            extension_allowed=extension_allowed,
            business_date=today,
            prepaid_starts_at=prepaid_starts_at,
        )


@merchant_router.post("/trial/preview", dependencies=WRITE)
async def trial_preview(
    merchant_id: UUID, data: TrialSelection, admin: PlatformAdmin, db: DB
) -> TrialPreview:
    async with db.begin():
        await _platform(db, admin, merchant_id)
        preview, _, _ = await service.trial_quote(
            db, merchant_id, data.days, data.branch_ids
        )
        return preview


@merchant_router.post("/trial/extension/preview", dependencies=WRITE)
async def extension_preview(
    merchant_id: UUID, data: TrialExtension, admin: PlatformAdmin, db: DB
) -> TrialPreview:
    async with db.begin():
        await _platform(db, admin, merchant_id)
        preview, _ = await service.trial_extension_quote(
            db, merchant_id, data.days, branch_id=data.branch_id
        )
        return preview


@merchant_router.post("/trial", status_code=201, dependencies=WRITE)
async def start_trial(
    merchant_id: UUID, data: TrialSelection, admin: PlatformAdmin, db: DB
) -> PeriodView:
    async with db.begin():
        await _platform(db, admin, merchant_id, write=True)
        return await service.activate_trial(
            db, merchant_id, admin.profile.id, data.days, data.branch_ids
        )


@merchant_router.post("/trial/extension", dependencies=WRITE)
async def extend_trial(
    merchant_id: UUID, data: TrialExtension, admin: PlatformAdmin, db: DB
) -> PeriodView:
    async with db.begin():
        await _platform(db, admin, merchant_id, write=True)
        return await service.extend_trial(
            db,
            merchant_id,
            admin.profile.id,
            data.days,
            data.expected_expires_at,
            branch_id=data.branch_id,
        )


@merchant_router.post("/purchase/preview", dependencies=WRITE)
async def purchase_preview(
    merchant_id: UUID, data: PurchaseRequest, admin: PlatformAdmin, db: DB
) -> QuoteView:
    async with db.begin():
        await _platform(db, admin, merchant_id)
        return (
            await service.quote_purchase(
                db, merchant_id, admin.profile.id, data, now=await service.db_now(db)
            )
        ).view


@merchant_router.post("/purchase", status_code=201, dependencies=WRITE)
async def purchase(
    merchant_id: UUID, data: ConfirmPurchase, admin: PlatformAdmin, db: DB
) -> ConfirmedPurchase:
    async with db.begin():
        await _platform(db, admin, merchant_id, write=True)
        request = PurchaseRequest.model_validate(data.model_dump(exclude={"payment"}))
        return await service.confirm_purchase(
            db, merchant_id, admin.profile.id, request, data.payment
        )


@merchant_router.post("/purchase/batch/preview", dependencies=WRITE)
async def batch_preview(
    merchant_id: UUID, data: BatchRequest, admin: PlatformAdmin, db: DB
) -> BatchPreview:
    async with db.begin():
        await _platform(db, admin, merchant_id)
        return await batch.preview(db, merchant_id, admin.profile.id, data)


@merchant_router.post("/purchase/batch", status_code=201, dependencies=WRITE)
async def confirm_batch(
    merchant_id: UUID, data: ConfirmBatch, admin: PlatformAdmin, db: DB
) -> ConfirmedBatch:
    async with db.begin():
        await _platform(db, admin, merchant_id, write=True)
        return await batch.confirm(db, merchant_id, admin.profile.id, data)


@merchant_router.post(
    "/periods/{period_id}/upgrade/preview", dependencies=WRITE, deprecated=True
)
async def upgrade_preview(
    merchant_id: UUID,
    period_id: UUID,
    data: UpgradeRequest,
    admin: PlatformAdmin,
    db: DB,
) -> QuoteView:
    async with db.begin():
        await _platform(db, admin, merchant_id)
        raise APIError(
            410,
            "BRANCH_UPGRADE_RETIRED",
            "Purchase independent coverage for the selected branch.",
        )


@merchant_router.post(
    "/periods/{period_id}/upgrade", status_code=201, dependencies=WRITE, deprecated=True
)
async def upgrade(
    merchant_id: UUID,
    period_id: UUID,
    data: ConfirmUpgrade,
    admin: PlatformAdmin,
    db: DB,
) -> ConfirmedPurchase:
    async with db.begin():
        await _platform(db, admin, merchant_id)
        raise APIError(
            410,
            "BRANCH_UPGRADE_RETIRED",
            "Purchase independent coverage for the selected branch.",
        )


async def _owner_scope(
    db: AsyncSession, owner: UserSession, requested: UUID | None = None
) -> UUID:
    merchant = merchant_scope(owner)
    if requested is not None and requested != merchant:
        raise HTTPException(404, "Merchant subscription not found.")
    await lock_owner_merchant(db, merchant, owner.claims, operational=False)
    return merchant


@owner_router.get("")
async def owner_status(
    owner: MerchantOwner, db: DB, include_branches: bool = True
) -> SubscriptionView:
    async with db.begin():
        merchant = await _owner_scope(db, owner)
        return await reporting.detail(
            db, merchant, await service.db_now(db), include_branches=include_branches
        )


@owner_router.get("/periods")
async def owner_history(
    filters: PeriodsQuery, owner: MerchantOwner, db: DB
) -> PaginatedResponse[PeriodView]:
    async with db.begin():
        return await reporting.periods(
            db, filters, await _owner_scope(db, owner, filters.merchant_id)
        )


@owner_router.get("/branches")
async def owner_branches(
    filters: Annotated[OwnerBranchFilters, Query()],
    owner: MerchantOwner,
    db: DB,
) -> PaginatedResponse[OwnerBranchSubscription]:
    async with db.begin():
        merchant = await _owner_scope(db, owner, filters.merchant_id)
        if filters.branch_id is not None:
            await branch_for_merchant(db, merchant, filters.branch_id)
        return await reporting.owner_branch_subscriptions(
            db, merchant, filters, await service.db_now(db)
        )


@owner_router.get("/periods/{period_id}")
async def owner_period(period_id: UUID, owner: MerchantOwner, db: DB) -> PeriodDetail:
    async with db.begin():
        return await _period(db, await _owner_scope(db, owner), period_id)


@owner_router.get("/payments")
async def owner_payments(
    filters: PaymentsQuery, owner: MerchantOwner, db: DB
) -> PaginatedResponse[PaymentView]:
    async with db.begin():
        return await reporting.payments(
            db, filters, await _owner_scope(db, owner, filters.merchant_id)
        )


@owner_router.get("/payments/{payment_id}")
async def owner_payment(payment_id: UUID, owner: MerchantOwner, db: DB) -> PaymentView:
    async with db.begin():
        return await _payment(db, payment_id, await _owner_scope(db, owner))

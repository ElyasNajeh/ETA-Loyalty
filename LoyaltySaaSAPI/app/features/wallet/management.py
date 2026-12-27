from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import func, literal, or_, select

from app.core.config import settings
from app.core.redis import get_redis, limit_request
from app.db.database import DB
from app.features.auth.cookies import require_trusted_origin
from app.features.authorization.dependency import MerchantOwner, merchant_scope
from app.features.authorization.staff import lock_owner_merchant
from app.features.branches.model import Branch
from app.features.branches.service import branch_for_merchant
from app.features.customers.model import Customer
from app.features.subscriptions.access import covered, require_coverage
from app.features.wallet.admin import (
    RETRYABLE_FAILURES,
    Observation,
    Provider,
    _job_rows,
    _records,
    retry_google_job,
)
from app.features.wallet.model import (
    BranchCardDesign,
    GoogleClass,
    JobStatus,
    WalletJob,
)
from app.shared.pagination import (
    CalendarFilters,
    ListFilters,
    PaginatedResponse,
    paginate,
)

router = APIRouter(prefix="/my/wallet", tags=["Merchant Wallet management"])


class RecordFilters(ListFilters, CalendarFilters):
    provider: Provider
    branch_id: UUID | None = None
    observation: Observation | None = None
    sort_by: Literal["created_at", "updated_at"] = "created_at"
    sort_direction: Literal["asc", "desc"] = "desc"


class MerchantWalletRecord(BaseModel):
    id: UUID
    customer_id: UUID
    customer_name: str
    branch_id: UUID
    branch_name: str
    branch_name_ar: str | None
    branch_name_en: str | None
    observation: Observation
    class_review: str | None
    created_at: datetime
    verification_changed_at: datetime
    update_status: JobStatus | None
    update_at: datetime | None


class MerchantWalletSummary(BaseModel):
    available: bool
    records: int
    device_reports: int
    pending: int
    completed: int
    failed: int
    google_save_links: int | None = None
    approved_classes: int | None = None
    classes: int | None = None


async def _owner_scope(db: DB, owner: MerchantOwner, branch: UUID | None) -> UUID:
    merchant = merchant_scope(owner)
    await lock_owner_merchant(db, merchant, owner.claims, operational=False)
    if branch is not None:
        await branch_for_merchant(db, merchant, branch)
    return merchant


def _scoped_records(merchant: UUID, provider: Provider, branch: UUID | None):
    data = _records()
    query = (
        select(
            data,
            Customer.registration_branch_id.label("branch_id"),
            Customer.full_name.label("customer_name"),
        )
        .join(
            Customer,
            (Customer.id == data.c.customer_id)
            & (Customer.merchant_id == data.c.merchant_id),
        )
        .where(data.c.merchant_id == merchant, data.c.provider == provider)
    )
    if branch is not None:
        query = query.where(Customer.registration_branch_id == branch)
    return query.subquery()


@router.get("/summary")
async def summary(
    request: Request,
    owner: MerchantOwner,
    db: DB,
    provider: Provider,
    branch_id: UUID | None = None,
) -> MerchantWalletSummary:
    async with db.begin():
        merchant = await _owner_scope(db, owner, branch_id)
        data = _scoped_records(merchant, provider, branch_id).c
        total, reports, links = (
            await db.execute(
                select(
                    func.count(),
                    func.count().filter(
                        data.observation.in_(("REGISTERED", "REPORTED_SAVED"))
                    ),
                    func.count().filter(data.save_link_generated),
                )
            )
        ).one()
        jobs = _job_rows().c
        query = select(
            func.count().filter(
                jobs.status.in_((JobStatus.PENDING, JobStatus.PROCESSING))
            ),
            func.count().filter(jobs.status == JobStatus.COMPLETED),
            func.count().filter(jobs.status == JobStatus.FAILED),
        ).where(jobs.merchant_id == merchant, jobs.provider == provider)
        if branch_id is not None:
            query = query.where(jobs.branch_id == branch_id)
        pending, completed, failed = (await db.execute(query)).one()
        approved, classes = None, None
        if provider == "GOOGLE":
            class_query = select(
                func.count().filter(GoogleClass.review_status == "APPROVED"),
                func.count(),
            ).where(
                GoogleClass.merchant_id == merchant,
            )
            if branch_id is not None:
                custom = (
                    select(BranchCardDesign.branch_id)
                    .where(
                        BranchCardDesign.merchant_id == merchant,
                        BranchCardDesign.branch_id == branch_id,
                    )
                    .exists()
                )
                class_query = class_query.where(
                    or_(
                        GoogleClass.branch_id == branch_id,
                        GoogleClass.branch_id.is_(None) & ~custom,
                    )
                )
            approved, classes = (await db.execute(class_query)).one()
        available = (
            settings.APPLE_WALLET_ENABLED
            and request.app.state.wallet_credentials is not None
            if provider == "APPLE"
            else settings.GOOGLE_WALLET_ENABLED
            and request.app.state.google_wallet is not None
        )
        return MerchantWalletSummary(
            available=available,
            records=total,
            device_reports=reports,
            pending=pending,
            completed=completed,
            failed=failed,
            google_save_links=links if provider == "GOOGLE" else None,
            approved_classes=approved,
            classes=classes,
        )


@router.get("/records")
async def records(
    filters: Annotated[RecordFilters, Query()], owner: MerchantOwner, db: DB
) -> PaginatedResponse[MerchantWalletRecord]:
    async with db.begin():
        merchant = await _owner_scope(db, owner, filters.branch_id)
        data = _scoped_records(merchant, filters.provider, filters.branch_id).c
        target = (
            WalletJob.pass_id
            if filters.provider == "APPLE"
            else WalletJob.google_object_id
        )
        latest = (
            select(WalletJob.status, WalletJob.updated_at)
            .where(
                WalletJob.merchant_id == merchant,
                target == data.id,
            )
            .order_by(WalletJob.created_at.desc(), WalletJob.id.desc())
            .limit(1)
            .correlate(data.id.table)
        )
        base = select(
            data.id,
            data.customer_id,
            data.customer_name,
            data.branch_id,
            data.observation,
            data.class_review,
            data.created_at,
            data.updated_at.label("verification_changed_at"),
            Branch.name.label("branch_name"),
            Branch.name_ar.label("branch_name_ar"),
            Branch.name_en.label("branch_name_en"),
            latest.with_only_columns(WalletJob.status)
            .scalar_subquery()
            .label("update_status"),
            latest.with_only_columns(WalletJob.updated_at)
            .scalar_subquery()
            .label("update_at"),
        ).join(
            Branch,
            (Branch.id == data.branch_id) & (Branch.merchant_id == data.merchant_id),
        )
        if filters.search:
            base = base.where(
                data.customer_name.icontains(filters.search, autoescape=True)
            )
        if filters.observation:
            base = base.where(data.observation == filters.observation)
        column = data[filters.sort_by]
        order = (
            (column.asc(), data.id.asc())
            if filters.sort_direction == "asc"
            else (column.desc(), data.id.desc())
        )
        return await paginate(
            db,
            base.where(*filters.date_predicates(data.created_at)).order_by(*order),
            MerchantWalletRecord,
            page=filters.page,
            page_size=filters.page_size,
            use_mappings=True,
        )


class GoogleJobFilters(ListFilters):
    branch_id: UUID | None = None
    status: JobStatus | None = None


class MerchantGoogleJob(BaseModel):
    id: UUID
    branch_id: UUID | None
    branch_name: str | None
    branch_name_ar: str | None
    branch_name_en: str | None
    kind: Literal["CLASS_SYNC", "OBJECT_SYNC"]
    status: JobStatus
    updated_at: datetime
    can_retry: bool


@router.get("/google/jobs")
async def google_jobs(
    filters: Annotated[GoogleJobFilters, Query()], owner: MerchantOwner, db: DB
) -> PaginatedResponse[MerchantGoogleJob]:
    async with db.begin():
        merchant = await _owner_scope(db, owner, filters.branch_id)
        jobs = _job_rows().c
        # The latest job alone is retryable, even when a filter hides its successor.
        newer = _job_rows().c
        latest = (
            ~select(newer.id)
            .where(
                newer.merchant_id == merchant,
                newer.record_id == jobs.record_id,
                newer.kind == jobs.kind,
                or_(
                    newer.created_at > jobs.created_at,
                    (newer.created_at == jobs.created_at) & (newer.id > jobs.id),
                ),
            )
            .exists()
        )
        eligible = (
            literal(settings.GOOGLE_WALLET_ENABLED)
            & Branch.is_active
            & latest
            & covered(merchant, jobs.branch_id)
            & (jobs.status == JobStatus.FAILED)
            & jobs.last_error.in_(RETRYABLE_FAILURES)
        )
        query = select(
            jobs.id,
            jobs.branch_id,
            jobs.kind,
            jobs.status,
            jobs.updated_at,
            Branch.name.label("branch_name"),
            Branch.name_ar.label("branch_name_ar"),
            Branch.name_en.label("branch_name_en"),
            func.coalesce(eligible, False).label("can_retry"),
        ).outerjoin(
            Branch, (Branch.id == jobs.branch_id) & (Branch.merchant_id == merchant)
        )
        query = query.where(jobs.merchant_id == merchant, jobs.provider == "GOOGLE")
        if filters.branch_id is not None:
            query = query.where(jobs.branch_id == filters.branch_id)
        if filters.status is not None:
            query = query.where(jobs.status == filters.status)
        return await paginate(
            db,
            query.order_by(jobs.created_at.desc(), jobs.id.desc()),
            MerchantGoogleJob,
            page=filters.page,
            page_size=filters.page_size,
            use_mappings=True,
        )


@router.post(
    "/google/jobs/{job_id}/retry",
    status_code=204,
    dependencies=[Depends(require_trusted_origin)],
)
async def retry_job(
    job_id: UUID,
    branch_id: UUID,
    owner: MerchantOwner,
    db: DB,
    redis: Annotated[Redis, Depends(get_redis)],
) -> None:
    await limit_request(redis, "wallet-owner-retry", str(owner.profile.id), 10)
    merchant = merchant_scope(owner)
    async with db.begin():
        await lock_owner_merchant(
            db, merchant, owner.claims, exclusive=True, operational=False
        )
        await branch_for_merchant(db, merchant, branch_id, active_only=True, lock=True)
        await require_coverage(db, merchant, branch_id)
        jobs = _job_rows().c
        original = await db.scalar(
            select(WalletJob)
            .join(jobs.id.table, jobs.id == WalletJob.id)
            .where(
                jobs.id == job_id,
                jobs.merchant_id == merchant,
                jobs.provider == "GOOGLE",
                jobs.branch_id == branch_id,
            )
        )
        if original is None:
            raise HTTPException(404, "Wallet job not found.")
        await retry_google_job(db, original, owner.profile.id, branch_id)

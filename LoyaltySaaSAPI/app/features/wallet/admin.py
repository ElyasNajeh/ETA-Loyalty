from datetime import datetime, time, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import (
    String,
    case,
    cast,
    func,
    literal,
    null,
    or_,
    select,
    text,
    union_all,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.business_time import BUSINESS_ZONE
from app.core.config import settings
from app.core.errors import APIError
from app.core.redis import get_redis, limit_request
from app.db.database import DB
from app.features.audit.service import record
from app.features.auth.cookies import require_trusted_origin
from app.features.authorization.dependency import PlatformAdmin
from app.features.authorization.registry import RoleName
from app.features.authorization.staff import lock_role_session
from app.features.authorization.tenant import lock_merchant
from app.features.customers.model import Customer
from app.features.merchants.model import Merchant
from app.features.subscriptions.schema import DateRange
from app.features.wallet.health import heartbeat_key
from app.features.wallet.model import (
    ACTIVE_JOBS,
    GoogleClass,
    GoogleObject,
    JobStatus,
    WalletJob,
    WalletPass,
    WalletRegistration,
)
from app.shared.bilingual import translated_search
from app.shared.pagination import ListFilters, PaginatedResponse, paginate

router = APIRouter(prefix="/admin/wallet", tags=["Platform Wallet monitoring"])
Provider = Literal["APPLE", "GOOGLE"]
Observation = Literal["REGISTERED", "REPORTED_SAVED", "NOT_REPORTED", "UNKNOWN"]
ClassReview = Literal["DRAFT", "UNDER_REVIEW", "APPROVED", "REJECTED"]
RETRYABLE_FAILURES = frozenset(
    {
        "GOOGLE_OAUTH_REJECTED",
        "GOOGLE_OAUTH_UNREACHABLE",
        "GOOGLE_ACCESS_DENIED",
        "GOOGLE_CLASS_REVIEW_REQUIRED",
        "GOOGLE_CLASS_REJECTED",
        "GOOGLE_CLASS_STATUS_UNKNOWN",
        "GOOGLE_RESOURCE_BUSY",
        "GOOGLE_COORDINATION_UNAVAILABLE",
        "GOOGLE_RATE_LIMIT",
    }
)


class WalletFilters(ListFilters, DateRange):
    merchant_id: UUID | None = None
    branch_id: UUID | None = None
    provider: Provider | None = None
    sort_by: Literal["created_at", "updated_at"] = "created_at"
    sort_direction: Literal["asc", "desc"] = "desc"


class RecordFilters(WalletFilters):
    observation: Observation | None = None


class JobFilters(WalletFilters):
    status: JobStatus | None = None
    record_id: UUID | None = None


class WalletRecord(BaseModel):
    id: UUID
    merchant_id: UUID
    merchant_name: str
    merchant_name_ar: str | None
    merchant_name_en: str | None
    branch_id: UUID
    customer_id: UUID
    provider: Provider
    observation: Observation
    save_link_generated: bool
    class_review: ClassReview | None
    created_at: datetime
    updated_at: datetime


class JobView(BaseModel):
    id: UUID
    merchant_id: UUID
    merchant_name: str
    merchant_name_ar: str | None
    merchant_name_en: str | None
    record_id: UUID
    provider: Provider
    kind: Literal["PASS_UPDATE", "CLASS_SYNC", "OBJECT_SYNC"]
    status: JobStatus
    attempts: int
    error: str | None
    created_at: datetime
    updated_at: datetime
    next_attempt_at: datetime
    can_retry: bool


class WalletSummary(BaseModel):
    apple_configured: bool
    apple_enabled: bool
    apple_ready: bool
    apns_enabled: bool
    google_configured: bool
    google_enabled: bool
    google_ready: bool
    worker_seen_at: datetime | None
    worker_status: Literal["OPERATIONAL", "UNKNOWN", "UNAVAILABLE"]
    apple_records: int
    apple_registered: int
    google_records: int
    google_links: int
    google_reported_saved: int
    pending: int
    completed: int
    failed: int
    last_completed_at: datetime | None


def _scope(query, filters: WalletFilters, source):
    for name in ("merchant_id", "branch_id", "provider"):
        if (value := getattr(filters, name)) is not None:
            query = query.where(source[name] == value)
    if filters.date_from:
        query = query.where(
            source.created_at
            >= datetime.combine(filters.date_from, time.min, BUSINESS_ZONE)
        )
    if filters.date_to:
        query = query.where(
            source.created_at
            < datetime.combine(
                filters.date_to + timedelta(days=1), time.min, BUSINESS_ZONE
            )
        )
    if filters.search:
        query = query.where(
            or_(
                translated_search(Merchant, filters.search, "name"),
                cast(source.id, String) == filters.search,
            )
        )
    return query


def _merchant_names():
    return tuple(
        getattr(Merchant, key).label(f"merchant_{key}")
        for key in ("name", "name_ar", "name_en")
    )


def _records():
    registered = (
        select(WalletRegistration.pass_id)
        .where(WalletRegistration.pass_id == WalletPass.id)
        .exists()
    )
    return union_all(
        select(
            WalletPass.id,
            WalletPass.merchant_id,
            WalletPass.customer_id,
            WalletPass.created_at,
            WalletPass.updated_at,
            literal("APPLE").label("provider"),
            case((registered, "REGISTERED"), else_="NOT_REPORTED").label("observation"),
            literal(False).label("save_link_generated"),
            cast(null(), String).label("class_review"),
        ),
        select(
            GoogleObject.id,
            GoogleObject.merchant_id,
            GoogleObject.customer_id,
            GoogleObject.created_at,
            GoogleObject.updated_at,
            literal("GOOGLE"),
            case(
                (GoogleObject.has_users.is_(True), "REPORTED_SAVED"),
                (GoogleObject.has_users.is_(False), "NOT_REPORTED"),
                else_="UNKNOWN",
            ),
            GoogleObject.issued_at.is_not(None),
            case(
                (
                    GoogleClass.review_status.in_(
                        ("DRAFT", "UNDER_REVIEW", "APPROVED", "REJECTED")
                    ),
                    GoogleClass.review_status,
                )
            ),
        ).outerjoin(GoogleClass, GoogleClass.id == GoogleObject.class_ref),
    ).subquery()


def _job_rows():
    job = WalletJob
    return (
        select(
            job.id,
            job.merchant_id,
            job.created_at,
            job.updated_at,
            job.next_attempt_at,
            job.attempts,
            job.status,
            job.last_error,
            func.coalesce(job.pass_id, job.google_class_id, job.google_object_id).label(
                "record_id"
            ),
            case((job.pass_id.is_not(None), "APPLE"), else_="GOOGLE").label("provider"),
            case(
                (job.pass_id.is_not(None), "PASS_UPDATE"),
                (job.google_class_id.is_not(None), "CLASS_SYNC"),
                else_="OBJECT_SYNC",
            ).label("kind"),
            func.coalesce(Customer.registration_branch_id, GoogleClass.branch_id).label(
                "branch_id"
            ),
        )
        .outerjoin(WalletPass, WalletPass.id == job.pass_id)
        .outerjoin(GoogleObject, GoogleObject.id == job.google_object_id)
        .outerjoin(GoogleClass, GoogleClass.id == job.google_class_id)
        .outerjoin(
            Customer,
            (Customer.merchant_id == job.merchant_id)
            & (
                Customer.id
                == func.coalesce(WalletPass.customer_id, GoogleObject.customer_id)
            ),
        )
        .subquery()
    )


def _sorted(query, source, filters: WalletFilters):
    column = source[filters.sort_by]
    return (
        query.order_by(column.asc(), source.id.asc())
        if filters.sort_direction == "asc"
        else query.order_by(column.desc(), source.id.desc())
    )


@router.get("/summary")
async def summary(
    admin: PlatformAdmin,
    db: DB,
    request: Request,
    redis: Annotated[Redis, Depends(get_redis)],
    merchant_id: UUID | None = None,
) -> WalletSummary:
    async with db.begin():
        await lock_role_session(db, admin.claims, RoleName.SUPER_ADMIN)
        data = _records().c
        records = select(
            func.count().filter(data.provider == "APPLE"),
            func.count().filter(data.observation == "REGISTERED"),
            func.count().filter(data.provider == "GOOGLE"),
            func.count().filter(data.save_link_generated),
            func.count().filter(data.observation == "REPORTED_SAVED"),
        ).select_from(data.id.table)
        job = WalletJob
        jobs = select(
            func.count().filter(
                job.status.in_((JobStatus.PENDING, JobStatus.PROCESSING))
            ),
            func.count().filter(job.status == JobStatus.COMPLETED),
            func.count().filter(job.status == JobStatus.FAILED),
            func.max(job.updated_at).filter(job.status == JobStatus.COMPLETED),
        )
        if merchant_id is not None:
            records, jobs = (
                records.where(data.merchant_id == merchant_id),
                jobs.where(job.merchant_id == merchant_id),
            )
        apple, registrations, google, links, observed = (
            await db.execute(records)
        ).one()
        pending, completed, failed, last_completed = (await db.execute(jobs)).one()
    try:
        raw = await redis.get(heartbeat_key())
        seen = (
            datetime.fromisoformat(raw.decode() if isinstance(raw, bytes) else raw)
            if raw
            else None
        )
        status = "OPERATIONAL" if seen else "UNKNOWN"
    except (RedisError, ValueError):
        seen, status = None, "UNAVAILABLE"
    return WalletSummary(
        apple_configured=all(
            (
                settings.APPLE_TEAM_ID,
                settings.APPLE_PASS_TYPE_ID,
                settings.APPLE_CERT_PATH,
                settings.APPLE_KEY_PATH,
                settings.APPLE_WWDR_CERT_PATH,
                settings.APPLE_ROOT_CERT_PATH,
                settings.APPLE_WEB_SERVICE_URL,
                settings.APPLE_TOKEN_ENCRYPTION_KEY,
            )
        ),
        google_configured=all(
            (
                settings.GOOGLE_WALLET_ISSUER_ID,
                settings.GOOGLE_WALLET_PROJECT_ID,
                settings.GOOGLE_WALLET_CREDENTIALS_PATH,
                settings.GOOGLE_WALLET_ASSET_BASE_URL,
            )
        ),
        apple_enabled=settings.APPLE_WALLET_ENABLED,
        apple_ready=getattr(request.app.state, "wallet_credentials", None) is not None,
        apns_enabled=settings.APPLE_APNS_ENABLED,
        google_enabled=settings.GOOGLE_WALLET_ENABLED,
        google_ready=getattr(request.app.state, "google_wallet", None) is not None,
        worker_seen_at=seen,
        worker_status=status,
        apple_records=apple,
        apple_registered=registrations,
        google_records=google,
        google_links=links,
        google_reported_saved=observed,
        pending=pending,
        completed=completed,
        failed=failed,
        last_completed_at=last_completed,
    )


@router.get("/records")
async def records(
    filters: Annotated[RecordFilters, Query()], admin: PlatformAdmin, db: DB
) -> PaginatedResponse[WalletRecord]:
    async with db.begin():
        await lock_role_session(db, admin.claims, RoleName.SUPER_ADMIN)
        data = _records()
        rows = (
            select(
                data,
                Customer.registration_branch_id.label("branch_id"),
                *_merchant_names(),
            )
            .join(
                Merchant,
                Merchant.id == data.c.merchant_id,
            )
            .join(
                Customer,
                (Customer.id == data.c.customer_id)
                & (Customer.merchant_id == data.c.merchant_id),
            )
            .subquery()
        )
        query = _scope(
            select(rows).join(Merchant, Merchant.id == rows.c.merchant_id),
            filters,
            rows.c,
        )
        if filters.observation is not None:
            query = query.where(rows.c.observation == filters.observation)
        return await paginate(
            db,
            _sorted(query, rows.c, filters),
            WalletRecord,
            page=filters.page,
            page_size=filters.page_size,
            use_mappings=True,
        )


@router.get("/jobs")
async def jobs(
    filters: Annotated[JobFilters, Query()], admin: PlatformAdmin, db: DB
) -> PaginatedResponse[JobView]:
    async with db.begin():
        await lock_role_session(db, admin.claims, RoleName.SUPER_ADMIN)
        rows = _job_rows()
        data = rows.c
        safe_error = case(
            (
                data.last_error.op("~")("^(APNS|GOOGLE|WALLET)_[A-Z_]{1,45}$"),
                data.last_error,
            ),
            (data.last_error.is_not(None), "WALLET_UPDATE_FAILED"),
        ).label("error")
        can_retry = (
            literal(settings.GOOGLE_WALLET_ENABLED)
            & (data.status == JobStatus.FAILED)
            & data.last_error.in_(RETRYABLE_FAILURES)
        )
        query = _scope(
            select(
                data.id,
                data.merchant_id,
                *_merchant_names(),
                data.record_id,
                data.provider,
                data.kind,
                data.status,
                data.attempts,
                safe_error,
                data.created_at,
                data.updated_at,
                data.next_attempt_at,
                func.coalesce(can_retry, False).label("can_retry"),
            ).join(Merchant, Merchant.id == data.merchant_id),
            filters,
            data,
        )
        if filters.status is not None:
            query = query.where(data.status == filters.status)
        if filters.record_id is not None:
            query = query.where(data.record_id == filters.record_id)
        return await paginate(
            db,
            _sorted(query, data, filters),
            JobView,
            page=filters.page,
            page_size=filters.page_size,
            use_mappings=True,
        )


@router.post(
    "/jobs/{job_id}/retry",
    status_code=204,
    dependencies=[Depends(require_trusted_origin)],
)
async def retry(
    job_id: UUID,
    admin: PlatformAdmin,
    db: DB,
    redis: Annotated[Redis, Depends(get_redis)],
) -> None:
    await limit_request(redis, "wallet-admin-retry", str(admin.profile.id), 10)
    async with db.begin():
        await lock_role_session(db, admin.claims, RoleName.SUPER_ADMIN)
        original = await db.get(WalletJob, job_id)
        if original is None:
            raise HTTPException(404, "Wallet job not found.")
        await lock_merchant(db, original.merchant_id, exclusive=True, active_only=False)
        await retry_google_job(db, original, admin.profile.id)


async def retry_google_job(
    db: AsyncSession, original: WalletJob, actor: UUID, branch_id: UUID | None = None
) -> None:
    """Queue one replacement while the caller holds the exclusive merchant lock."""
    job_id = original.id
    column = (
        WalletJob.google_class_id
        if original.google_class_id is not None
        else WalletJob.google_object_id
    )
    target = getattr(original, column.key)
    if not (
        settings.GOOGLE_WALLET_ENABLED
        and target
        and original.status == JobStatus.FAILED
        and original.last_error in RETRYABLE_FAILURES
    ):
        raise APIError(
            409,
            "WALLET_RETRY_UNAVAILABLE",
            "This wallet job is not eligible for retry.",
        )
    latest = await db.scalar(
        select(WalletJob.id)
        .where(column == target)
        .order_by(WalletJob.created_at.desc(), WalletJob.id.desc())
        .limit(1)
    )
    if latest != job_id:
        raise APIError(
            409,
            "WALLET_RETRY_SUPERSEDED",
            "A newer update already exists for this record.",
        )
    created = await db.scalar(
        insert(WalletJob)
        .values({WalletJob.merchant_id: original.merchant_id, column: target})
        .on_conflict_do_nothing(
            index_elements=[column],
            index_where=text(f"{ACTIVE_JOBS} AND {column.key} IS NOT NULL"),
        )
        .returning(WalletJob.id)
    )
    if created is None:
        raise APIError(
            409,
            "WALLET_RETRY_SUPERSEDED",
            "A newer update already exists for this record.",
        )
    record(
        db,
        actor_user_id=actor,
        merchant_id=original.merchant_id,
        branch_id=branch_id,
        action="wallet.update_retry",
        entity_type="wallet_job",
        entity_id=created,
        details={"previous_job": str(job_id)},
    )

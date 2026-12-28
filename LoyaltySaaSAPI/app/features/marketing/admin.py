from datetime import datetime, time, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import case, func, literal, or_, select, union_all

from app.core.business_time import BUSINESS_ZONE
from app.core.config import settings
from app.db.database import DB
from app.features.authorization.dependency import PlatformAdmin
from app.features.authorization.registry import RoleName
from app.features.authorization.staff import lock_role_session
from app.features.branches.model import Branch
from app.features.marketing import service
from app.features.marketing.model import (
    Campaign,
    CampaignRecipient,
    CampaignStatus,
    DeliveryProvider,
    RecipientStatus,
    TargetType,
)
from app.features.merchants.model import Merchant
from app.features.subscriptions.access import covered
from app.features.subscriptions.schema import DateRange
from app.features.wallet.proximity import LOCATION_LIMIT, open_at
from app.shared.bilingual import translated_search, translated_sort
from app.shared.pagination import ListFilters, PaginatedResponse, paginate

router = APIRouter(prefix="/admin/marketing", tags=["Platform marketing monitoring"])


class CampaignFilters(ListFilters, DateRange):
    merchant_id: UUID | None = None
    branch_id: UUID | None = None
    status: CampaignStatus | None = None
    target_type: TargetType | None = None
    provider: Literal["APPLE", "GOOGLE"] | None = None
    sort_by: Literal["created_at", "scheduled_at", "title"] = "created_at"
    sort_direction: Literal["asc", "desc"] = "desc"
    sort_language: Literal["ar", "en"] | None = None


class CampaignRecord(BaseModel):
    id: UUID
    merchant_id: UUID
    merchant_name: str
    merchant_name_ar: str | None
    merchant_name_en: str | None
    target_branch_id: UUID | None
    branch_name: str | None
    title: str
    title_ar: str | None
    title_en: str | None
    status: CampaignStatus
    target_type: TargetType
    delivery_provider: DeliveryProvider = DeliveryProvider.GOOGLE
    scheduled_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    daily_limit: int
    error: str | None
    recipients: int = 0
    accepted: int = 0
    failed: int = 0
    skipped: int = 0
    pending: int = 0


class CampaignInfo(CampaignRecord):
    message: str
    message_ar: str | None
    message_en: str | None
    failure_counts: dict[str, int]


class CampaignSummary(BaseModel):
    states: dict[CampaignStatus, int]
    recipient_states: dict[RecipientStatus, int]
    merchant_daily_limit: int | None
    remaining_today: int | None
    google_enabled: bool
    google_blocker: str | None
    apple_marketing_supported: bool = True
    apple_blocker: str | None = None


class ProximityFilters(ListFilters):
    merchant_id: UUID | None = None
    branch_id: UUID | None = None
    sort_language: Literal["ar", "en"] | None = None


class ProximityRow(BaseModel):
    id: UUID
    merchant_id: UUID
    merchant_name: str
    merchant_name_ar: str | None
    merchant_name_en: str | None
    name: str
    name_ar: str | None
    name_en: str | None
    has_coverage: bool
    eligible: bool
    requested_radius: int | None
    open_now: bool | None = None
    apple_available: bool
    google_available: bool


def _safe_error(column):
    return case(
        (
            column.op("~")(
                "^(GOOGLE_|APPLE_|APNS_|REWARD_|MARKETING_|CREATOR_|MERCHANT_|BRANCH_|DAILY_|SUBSCRIPTION_|CUSTOMER_)[A-Z_]{1,44}$"
            ),
            column,
        ),
        (column.is_not(None), "MARKETING_OPERATION_FAILED"),
    )


def _merchants():
    return [
        getattr(Merchant, name).label(f"merchant_{name}")
        for name in ("name", "name_ar", "name_en")
    ]


def _scope(query, filters: CampaignFilters):
    for key in ("merchant_id", "status", "target_type"):
        if (value := getattr(filters, key)) is not None:
            query = query.where(getattr(Campaign, key) == value)
    if filters.branch_id is not None:
        query = query.where(Campaign.target_branch_id == filters.branch_id)
    if filters.provider:
        query = query.where(
            Campaign.delivery_provider.in_((filters.provider, DeliveryProvider.BOTH))
        )
    if filters.search:
        query = query.where(
            or_(
                translated_search(Campaign, filters.search, "title"),
                translated_search(Merchant, filters.search, "name"),
            )
        )
    if filters.date_from is not None:
        query = query.where(
            Campaign.created_at
            >= datetime.combine(filters.date_from, time.min, BUSINESS_ZONE)
        )
    if filters.date_to is not None:
        query = query.where(
            Campaign.created_at
            < datetime.combine(
                filters.date_to + timedelta(days=1), time.min, BUSINESS_ZONE
            )
        )
    return query


def _campaign_rows():
    omitted = {"recipients", "accepted", "failed", "skipped", "pending"}
    computed = {
        **{column.key: column for column in _merchants()},
        "branch_name": Branch.name.label("branch_name"),
        "error": _safe_error(Campaign.last_error).label("error"),
        "daily_limit": Merchant.marketing_daily_limit.label("daily_limit"),
    }
    fields = [
        computed[key] if key in computed else getattr(Campaign, key)
        for key in CampaignRecord.model_fields
        if key not in omitted
    ]
    return (
        select(*fields)
        .join(Merchant, Merchant.id == Campaign.merchant_id)
        .outerjoin(Branch, Branch.id == Campaign.target_branch_id)
    )


def _outcomes(campaigns, provider=None):
    item = CampaignRecipient

    def channel(status, error):
        return select(
            item.campaign_id,
            item.customer_id,
            status.label("status"),
            error.label("error"),
        ).where(
            item.campaign_id.in_(campaigns),
            status.is_not(None),
        )

    google = channel(item.google_status, item.last_error)
    apple = channel(item.apple_status, item.apple_skip_reason).where(
        item.apple_skip_reason.is_distinct_from("APPLE_MARKETING_UNSUPPORTED")
    )
    return (
        google
        if provider == "GOOGLE"
        else apple
        if provider == "APPLE"
        else union_all(google, apple)
    ).subquery()


async def _counts(db, records: list[CampaignRecord], provider=None) -> None:
    if not records:
        return
    delivery = _outcomes([entry.id for entry in records], provider).c
    rows = await db.execute(
        select(delivery.campaign_id, delivery.status, func.count()).group_by(
            delivery.campaign_id, delivery.status
        )
    )
    grouped = {record.id: record for record in records}
    targets = await db.execute(
        select(
            delivery.campaign_id, func.count(func.distinct(delivery.customer_id))
        ).group_by(delivery.campaign_id)
    )
    for campaign_id, total in targets:
        grouped[campaign_id].recipients = total
    for campaign_id, status, count in rows:
        entry = grouped[campaign_id]
        if status in (RecipientStatus.PENDING, RecipientStatus.PROCESSING):
            entry.pending += count
        elif status == RecipientStatus.ACCEPTED:
            entry.accepted = count
        elif status == RecipientStatus.SKIPPED:
            entry.skipped = count
        else:
            entry.failed = count


@router.get("/summary")
async def summary(
    filters: Annotated[CampaignFilters, Query()], admin: PlatformAdmin, db: DB
) -> CampaignSummary:
    async with db.begin():
        await lock_role_session(db, admin.claims, RoleName.SUPER_ADMIN)
        campaigns = _scope(
            select(Campaign.id, Campaign.status).join(
                Merchant, Merchant.id == Campaign.merchant_id
            ),
            filters,
        ).subquery()
        states = dict(
            (
                await db.execute(
                    select(campaigns.c.status, func.count()).group_by(
                        campaigns.c.status
                    )
                )
            ).all()
        )
        delivered = _outcomes(select(campaigns.c.id), filters.provider).c
        recipients = dict(
            (
                await db.execute(
                    select(delivered.status, func.count()).group_by(delivered.status)
                )
            ).all()
        )
        merchant = (
            await db.get(Merchant, filters.merchant_id) if filters.merchant_id else None
        )
        limit = merchant.marketing_daily_limit if merchant is not None else None
        now = await db.scalar(select(func.statement_timestamp()))
        remaining = (
            max(0, limit - await service.used_today(db, merchant.id, now))
            if merchant is not None
            else None
        )
    return CampaignSummary(
        states=states,
        recipient_states=recipients,
        merchant_daily_limit=limit,
        remaining_today=remaining,
        google_enabled=settings.GOOGLE_WALLET_ENABLED,
        google_blocker=service.google_blocker(),
        apple_blocker=service.apple_blocker(),
    )


@router.get("/campaigns")
async def campaigns(
    filters: Annotated[CampaignFilters, Query()], admin: PlatformAdmin, db: DB
) -> PaginatedResponse[CampaignRecord]:
    async with db.begin():
        await lock_role_session(db, admin.claims, RoleName.SUPER_ADMIN)
        column = (
            translated_sort(Campaign, "title", filters.sort_language)
            if filters.sort_by == "title"
            else getattr(Campaign, filters.sort_by)
        )
        order = (
            (column.asc().nulls_last(), Campaign.id.asc())
            if filters.sort_direction == "asc"
            else (column.desc().nulls_last(), Campaign.id.desc())
        )
        query = _scope(_campaign_rows(), filters).order_by(*order)
        page = await paginate(
            db,
            query,
            CampaignRecord,
            page=filters.page,
            page_size=filters.page_size,
            use_mappings=True,
        )
        await _counts(db, page.items, filters.provider)
        return page


@router.get("/campaigns/{campaign_id}")
async def campaign_detail(
    campaign_id: UUID, admin: PlatformAdmin, db: DB
) -> CampaignInfo:
    async with db.begin():
        await lock_role_session(db, admin.claims, RoleName.SUPER_ADMIN)
        row = (
            (
                await db.execute(
                    _campaign_rows()
                    .add_columns(
                        Campaign.message, Campaign.message_ar, Campaign.message_en
                    )
                    .where(Campaign.id == campaign_id)
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise HTTPException(404, "Campaign not found.")
        delivered = _outcomes([campaign_id]).c
        reason = _safe_error(delivered.error)
        failures = dict(
            (
                await db.execute(
                    select(reason, func.count())
                    .where(delivered.error.is_not(None))
                    .group_by(reason)
                )
            ).all()
        )
        view = CampaignInfo.model_validate({**row, "failure_counts": failures})
        await _counts(db, [view])
        return view


@router.get("/proximity")
async def proximity(
    filters: Annotated[ProximityFilters, Query()], admin: PlatformAdmin, db: DB
) -> PaginatedResponse[ProximityRow]:
    async with db.begin():
        await lock_role_session(db, admin.claims, RoleName.SUPER_ADMIN)
        branch_scope = covered(Branch.merchant_id, Branch.id)

        def ranked(flag):
            candidates = select(
                Branch.id,
                func.row_number()
                .over(
                    partition_by=Branch.merchant_id,
                    order_by=(Branch.created_at, Branch.id),
                )
                .label("rank"),
            ).where(Branch.is_active, flag, branch_scope)
            if filters.merchant_id is not None:
                candidates = candidates.where(Branch.merchant_id == filters.merchant_id)
            return candidates.subquery()

        apple = ranked(Branch.apple_proximity_enabled)
        google = ranked(Branch.google_proximity_enabled)
        apple_eligible = func.coalesce(
            (apple.c.rank <= LOCATION_LIMIT) & Merchant.is_active, False
        )
        google_eligible = func.coalesce(
            (google.c.rank <= LOCATION_LIMIT) & Merchant.is_active, False
        )
        query = (
            select(
                Branch.id,
                Branch.merchant_id,
                *_merchants(),
                Branch.name,
                Branch.name_ar,
                Branch.name_en,
                Branch.working_hours,
                branch_scope.label("has_coverage"),
                or_(apple_eligible, google_eligible).label("eligible"),
                Branch.proximity_radius.label("requested_radius"),
                (apple_eligible & literal(settings.APPLE_WALLET_ENABLED)).label(
                    "apple_available"
                ),
                (google_eligible & literal(settings.GOOGLE_WALLET_ENABLED)).label(
                    "google_available"
                ),
            )
            .join(Merchant, Merchant.id == Branch.merchant_id)
            .outerjoin(apple, apple.c.id == Branch.id)
            .outerjoin(google, google.c.id == Branch.id)
            .where(Branch.proximity_enabled)
        )
        if filters.search:
            query = query.where(
                or_(
                    translated_search(Branch, filters.search, "name"),
                    translated_search(Merchant, filters.search, "name"),
                )
            )
        if filters.merchant_id is not None:
            query = query.where(Branch.merchant_id == filters.merchant_id)
        if filters.branch_id is not None:
            query = query.where(Branch.id == filters.branch_id)
        name = translated_sort(Branch, "name", filters.sort_language)
        page = await paginate(
            db,
            query.order_by(name, Branch.id),
            _ProximityRowWithHours,
            page=filters.page,
            page_size=filters.page_size,
            use_mappings=True,
        )
        now = await db.scalar(select(func.statement_timestamp()))
        return PaginatedResponse[ProximityRow](
            **page.model_dump(exclude={"items"}),
            items=[
                ProximityRow(
                    **row.model_dump(exclude={"working_hours", "open_now"}),
                    open_now=open_at(row.working_hours, now),
                )
                for row in page.items
            ],
        )


class _ProximityRowWithHours(ProximityRow):
    working_hours: dict | None

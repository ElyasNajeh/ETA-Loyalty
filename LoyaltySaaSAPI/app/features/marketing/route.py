from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from redis.asyncio import Redis
from sqlalchemy import literal, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import get_redis, limit_request
from app.db.database import DB
from app.features.audit.model import AuditLog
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
from app.features.customers.model import Customer
from app.features.marketing import birthday, observations, reactivation, service
from app.features.marketing.model import Campaign, CampaignRecipient
from app.features.marketing.schema import (
    AudienceInput,
    AudiencePreview,
    BirthdayScheduleView,
    BirthdaySettings,
    CampaignDetail,
    CampaignEdit,
    CampaignEvent,
    CampaignFilters,
    CampaignInput,
    CampaignView,
    MarketingPolicy,
    NotificationFilters,
    NotificationRow,
    PolicyPatch,
    ReactivationScheduleView,
    ReactivationSettings,
    RecipientView,
    RewardAlertSettings,
    SubmitCampaign,
)
from app.features.merchants.model import Merchant
from app.shared.pagination import Page, PageSize, PaginatedResponse, paginate

WRITE = [Depends(require_trusted_origin)]
owner_router = APIRouter(prefix="/my/marketing", tags=["Wallet marketing"])
support_router = APIRouter(
    prefix="/merchants/{merchant_id}/marketing", tags=["Wallet marketing support"]
)
Filters = Annotated[CampaignFilters, Query()]


@owner_router.get("/birthday")
async def birthday_settings(
    owner: MerchantOwner, db: DB
) -> BirthdayScheduleView | None:
    async with db.begin():
        merchant = await lock_owner_merchant(
            db, merchant_scope(owner), owner.claims, operational=False
        )
        return await birthday.read(db, merchant.id)


@owner_router.put("/birthday", dependencies=WRITE)
async def update_birthday_settings(
    data: BirthdaySettings,
    owner: MerchantOwner,
    db: DB,
    redis: Annotated[Redis, Depends(get_redis)],
) -> BirthdayScheduleView:
    await limit_request(redis, "marketing-birthday-settings", str(owner.profile.id), 15)
    async with db.begin():
        merchant = await lock_owner_merchant(
            db, merchant_scope(owner), owner.claims, exclusive=True
        )
        await birthday.save(db, merchant.id, owner.profile.id, data)
        record(
            db,
            actor_user_id=owner.profile.id,
            merchant_id=merchant.id,
            branch_id=None,
            action="marketing.birthday_settings_updated",
            entity_type="merchant",
            entity_id=merchant.id,
            details={"enabled": data.enabled, "days_before": data.days_before},
        )
        await db.flush()
        saved = await birthday.read(db, merchant.id)
    assert saved is not None
    return saved


@owner_router.get("/reactivation")
async def reactivation_settings(
    owner: MerchantOwner, db: DB
) -> ReactivationScheduleView | None:
    async with db.begin():
        merchant = await lock_owner_merchant(
            db, merchant_scope(owner), owner.claims, operational=False
        )
        return await reactivation.read(db, merchant.id)


@owner_router.put("/reactivation", dependencies=WRITE)
async def update_reactivation_settings(
    data: ReactivationSettings,
    owner: MerchantOwner,
    db: DB,
    redis: Annotated[Redis, Depends(get_redis)],
) -> ReactivationScheduleView:
    await limit_request(
        redis, "marketing-reactivation-settings", str(owner.profile.id), 15
    )
    async with db.begin():
        merchant = await lock_owner_merchant(
            db, merchant_scope(owner), owner.claims, exclusive=True
        )
        await reactivation.save(db, merchant.id, owner.profile.id, data)
        record(
            db,
            actor_user_id=owner.profile.id,
            merchant_id=merchant.id,
            branch_id=None,
            action="marketing.reactivation_settings_updated",
            entity_type="merchant",
            entity_id=merchant.id,
            details={"enabled": data.enabled, "inactivity_days": data.inactivity_days},
        )
        await db.flush()
        saved = await reactivation.read(db, merchant.id)
    assert saved is not None
    return saved


@owner_router.get("/policy")
async def own_policy(owner: MerchantOwner, db: DB) -> MarketingPolicy:
    async with db.begin():
        merchant = await lock_owner_merchant(
            db, merchant_scope(owner), owner.claims, operational=False
        )
        return await service.policy(db, merchant)


@owner_router.put("/reward-alerts", dependencies=WRITE)
async def update_reward_alerts(
    data: RewardAlertSettings,
    owner: MerchantOwner,
    db: DB,
    redis: Annotated[Redis, Depends(get_redis)],
) -> RewardAlertSettings:
    await limit_request(redis, "marketing-reward-alerts", str(owner.profile.id), 15)
    async with db.begin():
        merchant = await lock_owner_merchant(
            db, merchant_scope(owner), owner.claims, exclusive=True
        )
        if merchant.reward_alerts_enabled != data.enabled:
            merchant.reward_alerts_enabled = data.enabled
            record(
                db,
                actor_user_id=owner.profile.id,
                merchant_id=merchant.id,
                branch_id=None,
                action="marketing.reward_alerts_updated",
                entity_type="merchant",
                entity_id=merchant.id,
                details={"enabled": data.enabled},
            )
    return data


@owner_router.get("/campaigns")
async def own_history(
    owner: MerchantOwner, db: DB, filters: Filters
) -> PaginatedResponse[CampaignView]:
    async with db.begin():
        merchant = await lock_owner_merchant(
            db, merchant_scope(owner), owner.claims, operational=False
        )
        if filters.branch_id is not None:
            await branch_for_merchant(db, merchant.id, filters.branch_id)
        return await service.history(db, merchant.id, filters)


@owner_router.post("/audience/preview", dependencies=WRITE)
async def audience_preview(
    data: AudienceInput,
    owner: MerchantOwner,
    db: DB,
    request: Request,
    redis: Annotated[Redis, Depends(get_redis)],
) -> AudiencePreview:
    await limit_request(redis, "marketing-audience-preview", str(owner.profile.id), 30)
    client = getattr(request.app.state, "google_wallet", None)
    tenant = merchant_scope(owner)
    async with db.begin():
        merchant = await lock_owner_merchant(db, tenant, owner.claims)
        preview = await service.preview_filters(db, data, merchant)
        targets = (
            await observations.review_targets(
                db, tenant, service.audience(tenant, data, datetime.now(timezone.utc))
            )
            if client is not None and preview.google_delivery_blocker is None
            else []
        )
    if targets and await observations.refresh_saved(db, redis, client, tenant, targets):
        async with db.begin():
            merchant = await lock_owner_merchant(db, tenant, owner.claims)
            return await service.preview_filters(db, data, merchant)
    return preview


@owner_router.get("/notifications")
async def notification_history(
    filters: Annotated[NotificationFilters, Query()], owner: MerchantOwner, db: DB
) -> PaginatedResponse[NotificationRow]:
    async with db.begin():
        merchant = await lock_owner_merchant(
            db, merchant_scope(owner), owner.claims, operational=False
        )
        if filters.branch_id is not None:
            await branch_for_merchant(db, merchant.id, filters.branch_id)
        recipient = CampaignRecipient
        fields = (
            select(
                recipient.campaign_id,
                recipient.customer_id,
                Campaign.name,
                Campaign.title,
                Campaign.title_ar,
                Campaign.title_en,
                Customer.registration_branch_id.label("branch_id"),
                recipient.updated_at,
            )
            .select_from(recipient)
            .join(
                Campaign,
                (Campaign.id == recipient.campaign_id)
                & (Campaign.merchant_id == recipient.merchant_id),
            )
            .join(
                Customer,
                (Customer.id == recipient.customer_id)
                & (Customer.merchant_id == recipient.merchant_id),
            )
            .where(
                recipient.merchant_id == merchant.id,
                *filters.date_predicates(recipient.updated_at),
            )
        )
        if filters.branch_id is not None:
            fields = fields.where(Customer.registration_branch_id == filters.branch_id)
        if filters.campaign_id is not None:
            fields = fields.where(recipient.campaign_id == filters.campaign_id)
        if filters.customer_id is not None:
            fields = fields.where(recipient.customer_id == filters.customer_id)
        if filters.search:
            fields = fields.where(
                or_(
                    Campaign.name.icontains(filters.search, autoescape=True),
                    Campaign.title.icontains(filters.search, autoescape=True),
                    Campaign.title_ar.icontains(filters.search, autoescape=True),
                )
            )
        google = fields.add_columns(
            literal("GOOGLE").label("provider"),
            recipient.google_status.label("status"),
            recipient.attempt_count,
            recipient.accepted_at,
            recipient.last_error.label("reason"),
        ).where(recipient.google_status.is_not(None))
        apple = fields.add_columns(
            literal("APPLE").label("provider"),
            recipient.apple_status.label("status"),
            literal(0).label("attempt_count"),
            recipient.apple_accepted_at.label("accepted_at"),
            recipient.apple_skip_reason.label("reason"),
        ).where(
            recipient.apple_status.is_not(None),
            recipient.apple_skip_reason.is_distinct_from("APPLE_MARKETING_UNSUPPORTED"),
        )
        channels = {"GOOGLE": google, "APPLE": apple}
        records = (
            channels[filters.provider] if filters.provider else union_all(google, apple)
        ).subquery()
        query = select(records)
        if filters.status is not None:
            query = query.where(records.c.status == filters.status)
        stamp = (
            records.c.updated_at.asc()
            if filters.sort_direction == "asc"
            else records.c.updated_at.desc()
        )
        return await paginate(
            db,
            query.order_by(
                stamp, records.c.campaign_id, records.c.customer_id, records.c.provider
            ),
            NotificationRow,
            page=filters.page,
            page_size=filters.page_size,
            use_mappings=True,
        )


@owner_router.get("/campaigns/{campaign_id}/events")
async def campaign_events(
    campaign_id: UUID,
    owner: MerchantOwner,
    db: DB,
    page: Page = 1,
    page_size: PageSize = 20,
) -> PaginatedResponse[CampaignEvent]:
    async with db.begin():
        merchant = await lock_owner_merchant(
            db, merchant_scope(owner), owner.claims, operational=False
        )
        await service.scoped_campaign(db, merchant.id, campaign_id)
        query = (
            select(AuditLog.id, AuditLog.action, AuditLog.created_at)
            .where(
                AuditLog.merchant_id == merchant.id,
                AuditLog.entity_type == "marketing_campaign",
                AuditLog.entity_id == campaign_id,
                ~AuditLog.action.startswith("marketing.support_"),
            )
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        )
        return await paginate(
            db, query, CampaignEvent, page=page, page_size=page_size, use_mappings=True
        )


@owner_router.post("/campaigns", status_code=201, dependencies=WRITE)
async def create_campaign(
    data: CampaignInput, owner: MerchantOwner, db: DB
) -> CampaignDetail:
    async with db.begin():
        merchant = await lock_owner_merchant(db, merchant_scope(owner), owner.claims)
        return await service.create(db, merchant.id, owner.profile.id, data)


@owner_router.get("/campaigns/{campaign_id}")
async def own_campaign(
    campaign_id: UUID, owner: MerchantOwner, db: DB
) -> CampaignDetail:
    async with db.begin():
        merchant = await lock_owner_merchant(
            db, merchant_scope(owner), owner.claims, operational=False
        )
        return await service.detail(
            db, await service.scoped_campaign(db, merchant.id, campaign_id)
        )


@owner_router.put("/campaigns/{campaign_id}", dependencies=WRITE)
async def edit_campaign(
    campaign_id: UUID, data: CampaignEdit, owner: MerchantOwner, db: DB
) -> CampaignDetail:
    async with db.begin():
        merchant = await lock_owner_merchant(db, merchant_scope(owner), owner.claims)
        campaign = await service.scoped_campaign(
            db, merchant.id, campaign_id, lock=True
        )
        return await service.edit(db, campaign, owner.profile.id, data)


@owner_router.get("/campaigns/{campaign_id}/preview")
async def campaign_preview(
    campaign_id: UUID, owner: MerchantOwner, db: DB
) -> AudiencePreview:
    """Estimate current targeting without scheduling work or reserving allowance."""
    async with db.begin():
        merchant = await lock_owner_merchant(
            db, merchant_scope(owner), owner.claims, operational=False
        )
        campaign = await service.scoped_campaign(db, merchant.id, campaign_id)
        return await service.preview(db, campaign, merchant)


@owner_router.post(
    "/campaigns/{campaign_id}/submit", status_code=202, dependencies=WRITE
)
async def submit_campaign(
    campaign_id: UUID, data: SubmitCampaign, owner: MerchantOwner, db: DB
) -> CampaignView:
    """Queue asynchronous execution. Omit scheduled_at to request immediate execution."""
    async with db.begin():
        merchant = await lock_owner_merchant(
            db, merchant_scope(owner), owner.claims, exclusive=True
        )
        campaign = await service.scoped_campaign(
            db, merchant.id, campaign_id, lock=True
        )
        return await service.submit(db, campaign, merchant, owner.profile.id, data)


@owner_router.post("/campaigns/{campaign_id}/cancel", dependencies=WRITE)
async def cancel_campaign(
    campaign_id: UUID, owner: MerchantOwner, db: DB
) -> CampaignView:
    async with db.begin():
        merchant = await lock_owner_merchant(db, merchant_scope(owner), owner.claims)
        campaign = await service.scoped_campaign(
            db, merchant.id, campaign_id, lock=True
        )
        return await service.cancel(db, campaign, owner.profile.id)


async def _recipients(
    db: AsyncSession,
    merchant_id: UUID,
    campaign_id: UUID,
    page: int,
    size: int,
) -> PaginatedResponse[RecipientView]:
    query = (
        select(CampaignRecipient)
        .where(
            CampaignRecipient.merchant_id == merchant_id,
            CampaignRecipient.campaign_id == campaign_id,
        )
        .order_by(CampaignRecipient.customer_id)
    )
    return await paginate(db, query, RecipientView, page=page, page_size=size)


@owner_router.get("/campaigns/{campaign_id}/recipients")
async def own_recipients(
    campaign_id: UUID,
    owner: MerchantOwner,
    db: DB,
    page: Page = 1,
    page_size: PageSize = 20,
) -> PaginatedResponse[RecipientView]:
    async with db.begin():
        merchant = await lock_owner_merchant(
            db, merchant_scope(owner), owner.claims, operational=False
        )
        await service.scoped_campaign(db, merchant.id, campaign_id)
        return await _recipients(db, merchant.id, campaign_id, page, page_size)


async def _support(
    db: AsyncSession, merchant_id: UUID, admin: UserSession, *, write: bool = False
) -> Merchant:
    await lock_role_session(db, admin.claims, RoleName.SUPER_ADMIN)
    return await lock_merchant(db, merchant_id, exclusive=write, active_only=False)


@support_router.get("/policy")
async def support_policy(
    merchant_id: UUID, admin: PlatformAdmin, db: DB
) -> MarketingPolicy:
    async with db.begin():
        merchant = await _support(db, merchant_id, admin)
        result = await service.policy(db, merchant)
        record(
            db,
            actor_user_id=admin.profile.id,
            merchant_id=merchant_id,
            branch_id=None,
            action="marketing.support_policy",
            entity_type="merchant",
            entity_id=merchant_id,
            details={},
        )
        return result


@support_router.patch("/policy", dependencies=WRITE)
async def update_policy(
    merchant_id: UUID, data: PolicyPatch, admin: PlatformAdmin, db: DB
) -> MarketingPolicy:
    async with db.begin():
        merchant = await _support(db, merchant_id, admin, write=True)
        return await service.change_policy(db, merchant, admin.profile.id, data)


@support_router.get("/campaigns")
async def support_history(
    merchant_id: UUID, admin: PlatformAdmin, db: DB, filters: Filters
) -> PaginatedResponse[CampaignView]:
    async with db.begin():
        await _support(db, merchant_id, admin)
        page = await service.history(db, merchant_id, filters)
        record(
            db,
            actor_user_id=admin.profile.id,
            merchant_id=merchant_id,
            branch_id=None,
            action="marketing.support_history",
            entity_type="merchant",
            entity_id=merchant_id,
            details={},
        )
        return page


@support_router.get("/campaigns/{campaign_id}")
async def support_campaign(
    merchant_id: UUID, campaign_id: UUID, admin: PlatformAdmin, db: DB
) -> CampaignDetail:
    async with db.begin():
        await _support(db, merchant_id, admin)
        campaign = await service.scoped_campaign(db, merchant_id, campaign_id)
        service.audit(db, campaign, admin.profile.id, "support_campaign_viewed")
        return await service.detail(db, campaign)


@support_router.get("/campaigns/{campaign_id}/recipients")
async def support_recipients(
    merchant_id: UUID,
    campaign_id: UUID,
    admin: PlatformAdmin,
    db: DB,
    page: Page = 1,
    page_size: PageSize = 20,
) -> PaginatedResponse[RecipientView]:
    async with db.begin():
        await _support(db, merchant_id, admin)
        campaign = await service.scoped_campaign(db, merchant_id, campaign_id)
        service.audit(db, campaign, admin.profile.id, "support_recipients_viewed")
        return await _recipients(db, merchant_id, campaign_id, page, page_size)

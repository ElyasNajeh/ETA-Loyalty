from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import DB
from app.features.audit.service import record
from app.features.auth.cookies import require_trusted_origin
from app.features.authorization.dependency import MerchantOwner, PlatformAdmin, merchant_scope
from app.features.auth.dependency import UserSession
from app.features.authorization.registry import RoleName
from app.features.authorization.staff import lock_owner_merchant, lock_role_session
from app.features.authorization.tenant import lock_merchant
from app.features.marketing import service
from app.features.marketing.model import CampaignRecipient
from app.features.merchants.model import Merchant
from app.features.marketing.schema import (
    AudiencePreview, CampaignDetail, CampaignEdit, CampaignFilters, CampaignInput, CampaignView, MarketingPolicy,
    PolicyPatch, RecipientView, SubmitCampaign,
)
from app.shared.pagination import Page, PageSize, PaginatedResponse, paginate

WRITE = [Depends(require_trusted_origin)]
owner_router = APIRouter(prefix="/my/marketing", tags=["Wallet marketing"])
support_router = APIRouter(prefix="/merchants/{merchant_id}/marketing", tags=["Wallet marketing support"])
Filters = Annotated[CampaignFilters, Query()]


@owner_router.get("/policy")
async def own_policy(owner: MerchantOwner, db: DB) -> MarketingPolicy:
    async with db.begin():
        merchant = await lock_owner_merchant(db, merchant_scope(owner), owner.claims, operational=False)
        return await service.policy(db, merchant)


@owner_router.get("/campaigns")
async def own_history(owner: MerchantOwner, db: DB, filters: Filters) -> PaginatedResponse[CampaignView]:
    async with db.begin():
        merchant = await lock_owner_merchant(db, merchant_scope(owner), owner.claims, operational=False)
        return await service.history(db, merchant.id, filters)


@owner_router.post("/campaigns", status_code=201, dependencies=WRITE)
async def create_campaign(data: CampaignInput, owner: MerchantOwner, db: DB) -> CampaignDetail:
    async with db.begin():
        merchant = await lock_owner_merchant(db, merchant_scope(owner), owner.claims)
        return await service.create(db, merchant.id, owner.profile.id, data)


@owner_router.get("/campaigns/{campaign_id}")
async def own_campaign(campaign_id: UUID, owner: MerchantOwner, db: DB) -> CampaignDetail:
    async with db.begin():
        merchant = await lock_owner_merchant(db, merchant_scope(owner), owner.claims, operational=False)
        return await service.detail(db, await service.scoped_campaign(db, merchant.id, campaign_id))


@owner_router.put("/campaigns/{campaign_id}", dependencies=WRITE)
async def edit_campaign(campaign_id: UUID, data: CampaignEdit, owner: MerchantOwner, db: DB) -> CampaignDetail:
    async with db.begin():
        merchant = await lock_owner_merchant(db, merchant_scope(owner), owner.claims)
        campaign = await service.scoped_campaign(db, merchant.id, campaign_id, lock=True)
        return await service.edit(db, campaign, owner.profile.id, data)


@owner_router.get("/campaigns/{campaign_id}/preview")
async def campaign_preview(campaign_id: UUID, owner: MerchantOwner, db: DB) -> AudiencePreview:
    """Estimate current targeting without scheduling work or reserving allowance."""
    async with db.begin():
        merchant = await lock_owner_merchant(db, merchant_scope(owner), owner.claims, operational=False)
        campaign = await service.scoped_campaign(db, merchant.id, campaign_id)
        return await service.preview(db, campaign, merchant)


@owner_router.post("/campaigns/{campaign_id}/submit", status_code=202, dependencies=WRITE)
async def submit_campaign(campaign_id: UUID, data: SubmitCampaign, owner: MerchantOwner, db: DB) -> CampaignView:
    """Queue asynchronous execution. Omit scheduled_at to request immediate execution."""
    async with db.begin():
        merchant = await lock_owner_merchant(db, merchant_scope(owner), owner.claims, exclusive=True)
        campaign = await service.scoped_campaign(db, merchant.id, campaign_id, lock=True)
        return await service.submit(db, campaign, merchant, owner.profile.id, data)


@owner_router.post("/campaigns/{campaign_id}/cancel", dependencies=WRITE)
async def cancel_campaign(campaign_id: UUID, owner: MerchantOwner, db: DB) -> CampaignView:
    async with db.begin():
        merchant = await lock_owner_merchant(db, merchant_scope(owner), owner.claims)
        campaign = await service.scoped_campaign(db, merchant.id, campaign_id, lock=True)
        return await service.cancel(db, campaign, owner.profile.id)


async def _recipients(
    db: AsyncSession, merchant_id: UUID, campaign_id: UUID, page: int, size: int,
) -> PaginatedResponse[RecipientView]:
    query = select(CampaignRecipient).where(
        CampaignRecipient.merchant_id == merchant_id, CampaignRecipient.campaign_id == campaign_id,
    ).order_by(CampaignRecipient.customer_id)
    return await paginate(db, query, RecipientView, page=page, page_size=size)


@owner_router.get("/campaigns/{campaign_id}/recipients")
async def own_recipients(
    campaign_id: UUID, owner: MerchantOwner, db: DB, page: Page = 1, page_size: PageSize = 20,
) -> PaginatedResponse[RecipientView]:
    async with db.begin():
        merchant = await lock_owner_merchant(db, merchant_scope(owner), owner.claims, operational=False)
        await service.scoped_campaign(db, merchant.id, campaign_id)
        return await _recipients(db, merchant.id, campaign_id, page, page_size)


async def _support(db: AsyncSession, merchant_id: UUID, admin: UserSession, *, write: bool = False) -> Merchant:
    await lock_role_session(db, admin.claims, RoleName.SUPER_ADMIN)
    return await lock_merchant(db, merchant_id, exclusive=write, active_only=False)


@support_router.get("/policy")
async def support_policy(merchant_id: UUID, admin: PlatformAdmin, db: DB) -> MarketingPolicy:
    async with db.begin():
        merchant = await _support(db, merchant_id, admin)
        result = await service.policy(db, merchant)
        record(db, actor_user_id=admin.profile.id, merchant_id=merchant_id, branch_id=None,
               action="marketing.support_policy", entity_type="merchant", entity_id=merchant_id, details={})
        return result


@support_router.patch("/policy", dependencies=WRITE)
async def update_policy(merchant_id: UUID, data: PolicyPatch, admin: PlatformAdmin, db: DB) -> MarketingPolicy:
    async with db.begin():
        merchant = await _support(db, merchant_id, admin, write=True)
        return await service.change_policy(db, merchant, admin.profile.id, data)


@support_router.get("/campaigns")
async def support_history(merchant_id: UUID, admin: PlatformAdmin, db: DB, filters: Filters) -> PaginatedResponse[CampaignView]:
    async with db.begin():
        await _support(db, merchant_id, admin)
        page = await service.history(db, merchant_id, filters)
        record(db, actor_user_id=admin.profile.id, merchant_id=merchant_id, branch_id=None,
               action="marketing.support_history", entity_type="merchant", entity_id=merchant_id, details={})
        return page


@support_router.get("/campaigns/{campaign_id}")
async def support_campaign(merchant_id: UUID, campaign_id: UUID, admin: PlatformAdmin, db: DB) -> CampaignDetail:
    async with db.begin():
        await _support(db, merchant_id, admin)
        campaign = await service.scoped_campaign(db, merchant_id, campaign_id)
        service.audit(db, campaign, admin.profile.id, "support_campaign_viewed")
        return await service.detail(db, campaign)


@support_router.get("/campaigns/{campaign_id}/recipients")
async def support_recipients(
    merchant_id: UUID, campaign_id: UUID, admin: PlatformAdmin, db: DB, page: Page = 1, page_size: PageSize = 20,
) -> PaginatedResponse[RecipientView]:
    async with db.begin():
        await _support(db, merchant_id, admin)
        campaign = await service.scoped_campaign(db, merchant_id, campaign_id)
        service.audit(db, campaign, admin.profile.id, "support_recipients_viewed")
        return await _recipients(db, merchant_id, campaign_id, page, page_size)

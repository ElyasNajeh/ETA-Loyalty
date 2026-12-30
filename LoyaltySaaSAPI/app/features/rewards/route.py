from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile
from redis.asyncio import Redis

from app.core.redis import get_redis, limit_request
from app.db.database import DB
from app.features.auth.cookies import require_trusted_origin
from app.features.auth.dependency import ActiveUser
from app.features.authorization.dependency import (
    MerchantOwner,
    PlatformAdmin,
    merchant_scope,
    require_roles,
)
from app.features.authorization.registry import REWARDS_REDEEM, REWARDS_VIEW, RoleName
from app.features.authorization.staff import staff_scope
from app.features.loyalty import service as ledger
from app.features.loyalty.schema import CustomerIdentity, TransactionResponse
from app.features.rewards import redemption, service
from app.features.rewards.redemption_schema import (
    ConfirmRedemption,
    RedemptionLookup,
    RedemptionPreview,
    RedemptionPreviewInput,
)
from app.features.rewards.schema import (
    RewardCreate,
    RewardFilters,
    RewardPatch,
    RewardResponse,
)
from app.shared.pagination import PaginatedResponse

Cache = Annotated[Redis, Depends(get_redis)]
Filters = Annotated[RewardFilters, Query()]
ImageFile = Annotated[
    UploadFile, File(description="Single-frame PNG or JPEG up to 4 MiB")
]
WRITE = [Depends(require_trusted_origin)]
IMAGE_RESPONSE = {200: {"content": {"image/png": {}}}}
CONFLICT = {
    409: {
        "description": "The redemption preview is stale, available points are insufficient, or the key conflicts."
    }
}

router = APIRouter(
    prefix="/my/rewards",
    tags=["Rewards"],
    dependencies=[Depends(require_roles(RoleName.MERCHANT_OWNER, RoleName.EMPLOYEE))],
)
support_router = APIRouter(
    prefix="/merchants/{merchant_id}/rewards", tags=["Reward Support"]
)


@router.get("")
async def list_rewards(
    filters: Filters, actor: ActiveUser, db: DB
) -> PaginatedResponse[RewardResponse]:
    scope = staff_scope(actor, REWARDS_VIEW)
    return await service.list_rewards(db, scope.merchant_id, filters)


@router.post("", status_code=201, dependencies=WRITE)
async def create_reward(
    data: RewardCreate, owner: MerchantOwner, db: DB
) -> RewardResponse:
    return await service.create_reward(db, owner, merchant_scope(owner), data)


@router.post("/customer-lookup", dependencies=WRITE)
async def find_redemption_customer(
    data: RedemptionLookup,
    actor: ActiveUser,
    db: DB,
    redis: Cache,
) -> PaginatedResponse[CustomerIdentity]:
    """Find active customers by loyalty code, name or phone within the authenticated merchant."""
    scope = staff_scope(actor, REWARDS_REDEEM)
    await limit_request(redis, "redemption_customer_lookup", str(scope.user_id), 60)
    return await redemption.find_customer(db, scope, data)


@router.post("/redemptions/preview", dependencies=WRITE)
async def preview_redemption(
    data: RedemptionPreviewInput, actor: ActiveUser, db: DB, redis: Cache
) -> RedemptionPreview:
    """Read branch-specific redemption eligibility and the revisions required for confirmation."""
    scope = staff_scope(actor, REWARDS_REDEEM)
    await limit_request(redis, "redemption_preview", str(scope.user_id), 120)
    return await redemption.preview(db, scope, data)


@router.post("/redemptions", status_code=201, dependencies=WRITE, responses=CONFLICT)
async def confirm_redemption(
    data: ConfirmRedemption, actor: ActiveUser, db: DB, redis: Cache
) -> TransactionResponse:
    scope = staff_scope(actor, REWARDS_REDEEM)
    await limit_request(redis, "redemption_confirm", str(scope.user_id), 120)
    return await redemption.confirm(db, actor, data)


@router.get("/active")
async def active_reward(owner: MerchantOwner, db: DB) -> RewardResponse | None:
    """Identify the reward that occupies the merchant's activation slot."""
    return await service.active_reward(db, merchant_scope(owner))


@router.get("/{reward_id}")
async def get_reward(reward_id: UUID, actor: ActiveUser, db: DB) -> RewardResponse:
    scope = staff_scope(actor, REWARDS_VIEW)
    return RewardResponse.model_validate(
        await service.scoped_reward(db, scope.merchant_id, reward_id)
    )


@router.patch("/{reward_id}", dependencies=WRITE)
async def update_reward(
    reward_id: UUID, data: RewardPatch, owner: MerchantOwner, db: DB
) -> RewardResponse:
    return await service.update_reward(
        db, owner, merchant_scope(owner), reward_id, data
    )


@router.delete(
    "/{reward_id}",
    status_code=204,
    dependencies=WRITE,
    responses={409: {"description": "The reward has redemption history."}},
)
async def delete_reward(reward_id: UUID, owner: MerchantOwner, db: DB) -> Response:
    await service.delete_reward(db, owner, merchant_scope(owner), reward_id)
    return Response(status_code=204)


@router.put("/{reward_id}/image", dependencies=WRITE)
async def put_reward_image(
    reward_id: UUID, file: ImageFile, owner: MerchantOwner, db: DB
) -> RewardResponse:
    return await service.replace_reward_image(
        db, owner, merchant_scope(owner), reward_id, file
    )


@router.delete("/{reward_id}/image", status_code=204, dependencies=WRITE)
async def delete_reward_image(
    reward_id: UUID, owner: MerchantOwner, db: DB
) -> Response:
    await service.clear_reward_image(db, owner, merchant_scope(owner), reward_id)
    return Response(status_code=204)


@router.get("/{reward_id}/image", responses=IMAGE_RESPONSE, response_class=Response)
async def get_reward_image(reward_id: UUID, actor: ActiveUser, db: DB) -> Response:
    scope = staff_scope(actor, REWARDS_VIEW)
    async with db.begin():
        data = await service.read_reward_image(db, scope.merchant_id, reward_id)
    return Response(data, media_type="image/png")


@support_router.get("")
async def support_rewards(
    merchant_id: UUID, filters: Filters, admin: PlatformAdmin, db: DB
) -> PaginatedResponse[RewardResponse]:
    async with db.begin():
        await ledger.get_settings(db, merchant_id)
        page = await service.list_rewards(db, merchant_id, filters)
        service.audit_reward(
            db, admin, merchant_id, "support_list", None, returned=len(page.items)
        )
    return page


@support_router.get("/{reward_id}")
async def support_reward(
    merchant_id: UUID, reward_id: UUID, admin: PlatformAdmin, db: DB
) -> RewardResponse:
    async with db.begin():
        reward = await service.scoped_reward(db, merchant_id, reward_id)
        service.audit_reward(db, admin, merchant_id, "support_view", reward_id)
        return RewardResponse.model_validate(reward)


@support_router.get(
    "/{reward_id}/image", responses=IMAGE_RESPONSE, response_class=Response
)
async def support_reward_image(
    merchant_id: UUID, reward_id: UUID, admin: PlatformAdmin, db: DB
) -> Response:
    async with db.begin():
        data = await service.read_reward_image(db, merchant_id, reward_id)
        service.audit_reward(db, admin, merchant_id, "support_image", reward_id)
    return Response(data, media_type="image/png")

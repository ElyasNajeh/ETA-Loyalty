from fastapi import HTTPException
from sqlalchemy import String, case, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import API_V1_PREFIX
from app.features.merchants.model import Merchant
from app.features.rewards.model import Reward
from app.features.rewards.service import read_reward_image
from app.features.wallet.schema import PublicReward
from app.shared.pagination import PaginatedResponse, paginate


async def _public_merchant(db: AsyncSession, slug: str) -> Merchant:
    merchant = await db.scalar(select(Merchant).where(Merchant.slug == slug, Merchant.is_active).with_for_update(read=True))
    if merchant is None:
        raise HTTPException(404, "Merchant not found.")
    return merchant


async def rewards(
    db: AsyncSession, slug: str, page: int, page_size: int,
) -> PaginatedResponse[PublicReward]:
    async with db.begin():
        merchant = await _public_merchant(db, slug)
        image_prefix = literal(f"{API_V1_PREFIX}/public/merchants/{slug}/rewards/images/", type_=String)
        statement = select(
            Reward.name, Reward.name_ar, Reward.name_en, Reward.description, Reward.description_ar, Reward.description_en,
            Reward.reward_type, Reward.points_required, Reward.reward_value, Reward.currency,
            case((Reward.image_path.is_not(None), image_prefix + Reward.image_path)).label("image_url"),
        ).where(Reward.merchant_id == merchant.id, Reward.is_active).order_by(Reward.created_at, Reward.id)
        return await paginate(db, statement, PublicReward, page=page, page_size=page_size, use_mappings=True)


async def reward_image(db: AsyncSession, slug: str, image_key: str) -> bytes:
    async with db.begin():
        merchant = await _public_merchant(db, slug)
        reward_id = await db.scalar(
            select(Reward.id).where(Reward.merchant_id == merchant.id, Reward.is_active, Reward.image_path == image_key)
            .with_for_update(read=True)
        )
        if reward_id is None:
            raise HTTPException(404, "Reward image not found.")
        return await read_reward_image(db, merchant.id, reward_id)

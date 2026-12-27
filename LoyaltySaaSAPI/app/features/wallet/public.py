from typing import Literal

from fastapi import HTTPException
from sqlalchemy import String, case, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import API_V1_PREFIX
from app.features.customers.model import Customer
from app.features.customers.proof import wallet_profile
from app.features.loyalty.balances import redeemable_balance
from app.features.loyalty.model import CustomerBranchBalance, LoyaltySettings
from app.features.merchants.model import Merchant
from app.features.rewards.model import Reward
from app.features.rewards.service import read_reward_image
from app.features.wallet.branch_design import design_image, effective_design
from app.features.wallet.schema import (
    CustomerRewardProgress,
    CustomerRewards,
    PublicReward,
)
from app.shared.pagination import PaginatedResponse, paginate


async def _public_merchant(db: AsyncSession, slug: str) -> Merchant:
    merchant = await db.scalar(
        select(Merchant)
        .where(Merchant.slug == slug, Merchant.is_active)
        .with_for_update(read=True)
    )
    if merchant is None:
        raise HTTPException(404, "Merchant not found.")
    return merchant


def _catalog(merchant: Merchant):
    image_prefix = literal(
        f"{API_V1_PREFIX}/public/merchants/{merchant.slug}/rewards/images/",
        type_=String,
    )
    return (
        select(
            Reward.name,
            Reward.name_ar,
            Reward.name_en,
            Reward.description,
            Reward.description_ar,
            Reward.description_en,
            Reward.reward_type,
            Reward.points_required,
            Reward.reward_value,
            Reward.currency,
            case(
                (Reward.image_path.is_not(None), image_prefix + Reward.image_path)
            ).label("image_url"),
        )
        .where(Reward.merchant_id == merchant.id, Reward.is_active)
        .order_by(Reward.created_at, Reward.id)
    )


async def rewards(
    db: AsyncSession,
    slug: str,
    page: int,
    page_size: int,
) -> PaginatedResponse[PublicReward]:
    async with db.begin():
        statement = _catalog(await _public_merchant(db, slug))
        return await paginate(
            db,
            statement,
            PublicReward,
            page=page,
            page_size=page_size,
            use_mappings=True,
        )


async def customer_rewards(
    db: AsyncSession, proof: str, page: int, page_size: int
) -> CustomerRewards:
    profile = await wallet_profile(db, proof)
    if profile is None:
        raise HTTPException(401, "A valid customer proof is required.")
    merchant, customer, _ = profile
    async with db.begin():
        # Compute all eligibility from a fresh ledger balance and current policy in one snapshot.
        snapshot = await db.execute(
            select(
                LoyaltySettings.allow_cross_branch_redemption,
                Customer.points_balance,
                func.coalesce(CustomerBranchBalance.points_balance, 0),
            )
            .select_from(Customer)
            .join(LoyaltySettings, LoyaltySettings.merchant_id == Customer.merchant_id)
            .outerjoin(
                CustomerBranchBalance,
                (CustomerBranchBalance.merchant_id == Customer.merchant_id)
                & (CustomerBranchBalance.customer_id == Customer.id)
                & (CustomerBranchBalance.branch_id == Customer.registration_branch_id),
            )
            .where(Customer.id == customer.id, Customer.merchant_id == merchant.id)
        )
        cross_branch, total, branch = snapshot.one()
        available = redeemable_balance(
            total,
            {customer.registration_branch_id: branch},
            customer.registration_branch_id,
            cross_branch,
        )
        statement = _catalog(merchant).add_columns(
            Reward.id,
            (Reward.points_required <= available).label("eligible"),
            func.greatest(0, Reward.points_required - available).label(
                "remaining_points"
            ),
        )
        paged = await paginate(
            db,
            statement,
            CustomerRewardProgress,
            page=page,
            page_size=page_size,
            use_mappings=True,
        )
        return CustomerRewards(redeemable_balance=available, rewards=paged)


async def reward_image(db: AsyncSession, slug: str, image_key: str) -> bytes:
    async with db.begin():
        merchant = await _public_merchant(db, slug)
        reward_id = await db.scalar(
            select(Reward.id)
            .where(
                Reward.merchant_id == merchant.id,
                Reward.is_active,
                Reward.image_path == image_key,
            )
            .with_for_update(read=True)
        )
        if reward_id is None:
            raise HTTPException(404, "Reward image not found.")
        return await read_reward_image(db, merchant.id, reward_id)


async def customer_design_image(
    db: AsyncSession, proof: str, kind: Literal["logo", "strip"]
) -> bytes:
    profile = await wallet_profile(db, proof)
    if profile is None:
        raise HTTPException(401, "A valid customer proof is required.")
    merchant, customer, _ = profile
    async with db.begin():
        design, custom = await effective_design(
            db, merchant.id, customer.registration_branch_id
        )
    return await design_image(merchant, design, custom, kind)

from typing import Literal

from anyio import to_thread
from fastapi import HTTPException
from sqlalchemy import String, case, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import API_V1_PREFIX
from app.features.branches.model import Branch
from app.features.customers.model import Customer
from app.features.customers.proof import wallet_profile
from app.features.loyalty.balances import redeemable_balance
from app.features.loyalty.model import CustomerBranchBalance, LoyaltySettings
from app.features.merchants.model import Merchant
from app.features.rewards.model import Reward
from app.features.rewards.service import read_reward_image
from app.features.rewards.value import maximum_value, point_cost
from app.features.subscriptions.access import covered
from app.features.wallet.branch_design import design_image, effective_design
from app.features.wallet.model import CardDesign
from app.features.wallet.schema import (
    CustomerRewardProgress,
    CustomerRewards,
    PublicProgram,
    PublicProgramBranch,
    PublicReward,
)
from app.shared.images import read_image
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


def _active_reward(merchant: Merchant):
    current = (
        select(LoyaltySettings.program_type)
        .where(LoyaltySettings.merchant_id == merchant.id)
        .scalar_subquery()
    )
    return (
        Reward.merchant_id == merchant.id,
        Reward.is_active,
        Reward.program_type == current,
    )


def _catalog(merchant: Merchant, program_type=None):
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
            Reward.program_type,
            Reward.points_required,
            Reward.reward_value,
            Reward.currency,
            case(
                (Reward.image_path.is_not(None), image_prefix + Reward.image_path)
            ).label("image_url"),
        )
        .where(
            *(
                _active_reward(merchant)
                if program_type is None
                else (
                    Reward.merchant_id == merchant.id,
                    Reward.is_active,
                    Reward.program_type == program_type,
                )
            )
        )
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
                LoyaltySettings.program_type,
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
        cross_branch, program_type, total, branch = snapshot.one()
        available = redeemable_balance(
            total,
            {customer.registration_branch_id: branch},
            customer.registration_branch_id,
            cross_branch,
        )
        statement = _catalog(merchant, program_type).add_columns(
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
        for reward in paged.items:
            maximum = maximum_value(reward, available)
            if maximum is not None:
                reward.maximum_voucher_amount = str(maximum)
                reward.eligible = maximum >= 1
                reward.remaining_points = max(0, point_cost(reward, 1) - available)
        return CustomerRewards(
            program_type=program_type, redeemable_balance=available, rewards=paged
        )


async def reward_image(db: AsyncSession, slug: str, image_key: str) -> bytes:
    async with db.begin():
        merchant = await _public_merchant(db, slug)
        reward_id = await db.scalar(
            select(Reward.id)
            .where(
                *_active_reward(merchant),
                Reward.image_path == image_key,
            )
            .with_for_update(read=True)
        )
        if reward_id is None:
            raise HTTPException(404, "Reward image not found.")
        return await read_reward_image(db, merchant.id, reward_id)


async def customer_design_image(
    db: AsyncSession, proof: str, kind: Literal["logo", "strip", "stamp"]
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


async def program_information(
    db: AsyncSession, slug: str, page: int, page_size: int
) -> PublicProgram:
    async with db.begin():
        merchant = await _public_merchant(db, slug)
        program, color = (
            await db.execute(
                select(LoyaltySettings, CardDesign.background_color)
                .outerjoin(
                    CardDesign, CardDesign.merchant_id == LoyaltySettings.merchant_id
                )
                .where(LoyaltySettings.merchant_id == merchant.id),
            )
        ).one()
        branches = await paginate(
            db,
            select(Branch)
            .where(
                Branch.merchant_id == merchant.id,
                Branch.is_active,
                covered(merchant.id, Branch.id),
            )
            .order_by(Branch.name, Branch.id),
            PublicProgramBranch,
            page=page,
            page_size=page_size,
        )
        return PublicProgram(
            name=merchant.name,
            name_ar=merchant.name_ar,
            name_en=merchant.name_en,
            description=merchant.description,
            description_ar=merchant.description_ar,
            description_en=merchant.description_en,
            phone=merchant.phone,
            email=merchant.email,
            has_logo=bool(merchant.logo),
            background_color=color,
            program_type=program.program_type,
            earning_mode=program.earning_mode,
            points_per_rule=program.points_per_rule,
            currency=program.currency,
            purchase_amount_per_rule=program.purchase_amount_per_rule,
            minimum_purchase_amount=program.minimum_purchase_amount,
            maximum_points_per_transaction=program.maximum_points_per_transaction,
            rounding_mode=program.rounding_mode,
            allow_cross_branch_redemption=program.allow_cross_branch_redemption,
            branches=branches,
        )


async def program_logo(db: AsyncSession, slug: str) -> bytes:
    async with db.begin():
        merchant = await _public_merchant(db, slug)
        if not merchant.logo:
            raise HTTPException(404, "Merchant logo not found.")
        try:
            return await to_thread.run_sync(
                read_image, "merchant-logos", merchant.id, merchant.logo
            )
        except (OSError, ValueError):
            raise HTTPException(404, "Merchant logo not found.") from None

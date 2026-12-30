"""Whole voucher values for the active points reward."""

from sqlalchemy import String, case, func, literal, select
from sqlalchemy.orm import aliased

from app.features.branches.model import Branch
from app.features.customers.model import Customer
from app.features.loyalty.model import (
    CustomerBranchBalance,
    LoyaltySettings,
    ProgramType,
)
from app.features.merchants.model import Merchant
from app.features.rewards.model import Reward, RewardType
from app.features.subscriptions.access import covered


def voucher_rate(reward):
    if (
        reward.program_type == ProgramType.POINTS
        and reward.reward_type == RewardType.VOUCHER
    ):
        return reward.reward_value.as_integer_ratio()
    return None


def maximum_value(reward, points: int) -> int | None:
    rate = voucher_rate(reward)
    if rate is None:
        return None
    numerator, denominator = rate
    return points * numerator // (reward.points_required * denominator)


def point_cost(reward, amount: int) -> int:
    numerator, denominator = reward.reward_value.as_integer_ratio()
    dividend = amount * reward.points_required * denominator
    return (dividend + numerator - 1) // numerator


def has_active_voucher(merchant_id):
    return (
        select(Reward.id)
        .where(
            Reward.merchant_id == merchant_id,
            Reward.is_active,
            Reward.reward_type == RewardType.VOUCHER,
            Reward.program_type == ProgramType.POINTS,
            select(LoyaltySettings.merchant_id)
            .where(
                LoyaltySettings.merchant_id == Reward.merchant_id,
                LoyaltySettings.program_type == ProgramType.POINTS,
            )
            .exists(),
        )
        .correlate_except(Reward)
        .exists()
    )


def can_redeem(points):
    """SQL eligibility test for the minimum whole voucher or a fixed reward."""
    return case(
        (
            (Reward.program_type == ProgramType.POINTS)
            & (Reward.reward_type == RewardType.VOUCHER),
            points * Reward.reward_value >= Reward.points_required,
        ),
        else_=points >= Reward.points_required,
    )


def customer_voucher(branch_id=None, *, branch_points: int | None = None):
    """Return a scoped JSON amount using the same exact quotient as maximum_value."""
    branch = aliased(Branch)
    scope = Customer.registration_branch_id if branch_id is None else branch_id
    local = (
        literal(branch_points)
        if branch_points is not None
        else (
            select(CustomerBranchBalance.points_balance)
            .where(
                CustomerBranchBalance.customer_id == Customer.id,
                CustomerBranchBalance.merchant_id == Customer.merchant_id,
                CustomerBranchBalance.branch_id == scope,
            )
            .correlate(Customer)
            .scalar_subquery()
        )
    )
    available = case(
        (LoyaltySettings.allow_cross_branch_redemption, Customer.points_balance),
        else_=func.coalesce(local, 0),
    )
    return (
        select(
            func.jsonb_build_object(
                "amount",
                func.div(available * Reward.reward_value, Reward.points_required).cast(
                    String
                ),
                "currency",
                Reward.currency,
                "branch_id",
                branch.id,
                "branch_name",
                branch.name,
                "branch_name_ar",
                branch.name_ar,
                "branch_name_en",
                branch.name_en,
            )
        )
        .select_from(Reward)
        .join(LoyaltySettings, LoyaltySettings.merchant_id == Reward.merchant_id)
        .join(Merchant, Merchant.id == Reward.merchant_id)
        .join(branch, (branch.merchant_id == Reward.merchant_id) & (branch.id == scope))
        .where(
            Reward.merchant_id == Customer.merchant_id,
            Customer.is_active,
            Merchant.is_active,
            branch.is_active,
            covered(Reward.merchant_id, branch.id),
            Reward.is_active,
            Reward.reward_type == RewardType.VOUCHER,
            Reward.program_type == ProgramType.POINTS,
            LoyaltySettings.program_type == ProgramType.POINTS,
        )
        .correlate(Customer)
        .scalar_subquery()
    )

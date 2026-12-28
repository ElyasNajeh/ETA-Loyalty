from uuid import uuid4

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.features.branches.model import Branch
from app.features.customers.model import Customer
from app.features.customers.proof import has_promotional_consent
from app.features.loyalty.model import (
    CustomerBranchBalance,
    LoyaltySettings,
    LoyaltyTransaction,
)
from app.features.loyalty.schema import TransactionResponse
from app.features.marketing import service
from app.features.marketing.model import (
    Campaign,
    CampaignRecipient,
    CampaignStatus,
    DeliveryProvider,
    TargetType,
)
from app.features.merchants.model import Merchant
from app.features.rewards.model import Reward
from app.features.subscriptions.access import covered
from app.features.users.model import OWNER_ROLE, User


async def enqueue(
    db: AsyncSession,
    transaction: TransactionResponse,
    program: LoyaltySettings,
    branch_before: int,
) -> None:
    if transaction.points_delta <= 0 or (
        service.apple_blocker() and service.google_blocker()
    ):
        return
    tenant = transaction.merchant_id
    before = (
        transaction.balance_before
        if program.allow_cross_branch_redemption
        else branch_before
    )
    after = before + transaction.points_delta
    owner = (
        await db.execute(
            select(User.id, Merchant.slug)
            .join(Merchant, Merchant.id == User.merchant_id)
            .where(
                Merchant.id == tenant,
                Merchant.is_active,
                Merchant.marketing_enabled,
                Merchant.reward_alerts_enabled,
                User.role_id == OWNER_ROLE,
                User.is_active,
                has_promotional_consent(tenant, transaction.customer_id),
                select(Reward.id)
                .where(
                    Reward.merchant_id == tenant,
                    Reward.is_active,
                    Reward.program_type == transaction.program_type,
                    Reward.points_required > before,
                    Reward.points_required <= after,
                )
                .exists(),
            )
            .order_by(User.id)
            .limit(1)
        )
    ).one_or_none()
    if owner is None:
        return
    campaign = Campaign(
        id=uuid4(),
        merchant_id=tenant,
        created_by_user_id=owner.id,
        title="A loyalty reward is available",
        title_en="A loyalty reward is available",
        title_ar="مكافأة ولاء متاحة",
        message="You can now redeem a reward. Check your available rewards.",
        message_en="You can now redeem a reward. Check your available rewards.",
        message_ar="يمكنك الآن استبدال مكافأة. اطّلع على مكافآتك المتاحة.",
        link=f"{settings.PUBLIC_BASE_URL.rstrip('/')}/rewards/{owner.slug}"
        if settings.PUBLIC_BASE_URL.startswith("https://")
        else None,
        target_type=TargetType.SELECTED_CUSTOMERS,
        delivery_provider=DeliveryProvider.BOTH,
        status=CampaignStatus.SCHEDULED,
        execution_key=transaction.id,
        reward_origin_id=transaction.id,
        reward_floor=before,
        reward_ceiling=after,
    )
    db.add(campaign)
    await db.flush()
    db.add(
        CampaignRecipient(
            campaign_id=campaign.id,
            customer_id=transaction.customer_id,
            merchant_id=tenant,
        )
    )


def still_eligible():
    transaction = LoyaltyTransaction
    program = LoyaltySettings
    branch_balance = (
        select(CustomerBranchBalance.points_balance)
        .where(
            CustomerBranchBalance.merchant_id == transaction.merchant_id,
            CustomerBranchBalance.branch_id == transaction.branch_id,
            CustomerBranchBalance.customer_id == Customer.id,
        )
        .correlate(transaction, Customer)
        .scalar_subquery()
    )
    current = case(
        (program.allow_cross_branch_redemption, Customer.points_balance),
        else_=func.coalesce(branch_balance, 0),
    )
    return (
        select(Reward.id)
        .select_from(transaction)
        .join(program, program.merchant_id == transaction.merchant_id)
        .join(
            Branch,
            (Branch.id == transaction.branch_id)
            & (Branch.merchant_id == transaction.merchant_id),
        )
        .join(
            Reward,
            (Reward.merchant_id == transaction.merchant_id)
            & (Reward.program_type == program.program_type),
        )
        .where(
            transaction.id == Campaign.reward_origin_id,
            transaction.merchant_id == Campaign.merchant_id,
            transaction.customer_id == Customer.id,
            program.program_type == transaction.program_type,
            Branch.is_active,
            covered(Branch.merchant_id, Branch.id),
            Reward.is_active,
            Reward.points_required > Campaign.reward_floor,
            Reward.points_required <= Campaign.reward_ceiling,
            Reward.points_required <= current,
        )
        .correlate(Campaign, Customer)
        .exists()
    )

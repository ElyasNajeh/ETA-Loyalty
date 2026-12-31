from sqlalchemy import func, or_, select

from app.features.branches.model import Branch
from app.features.customers.model import Customer
from app.features.customers.proof import has_promotional_consent
from app.features.marketing.model import (
    Campaign,
    CampaignRecipient,
    DeliveryProvider,
    RecipientStatus,
)
from app.features.marketing.reactivation import still_eligible as reactivation_eligible
from app.features.marketing.reward_alerts import still_eligible
from app.features.merchants.model import Merchant
from app.features.subscriptions.access import continuously_covered


def latest_offer(merchant_id, customer_id):
    """Return the latest approved pass content for the current customer snapshot."""
    recipient = CampaignRecipient
    return (
        select(
            func.jsonb_build_object(
                "id",
                Campaign.id,
                "title",
                Campaign.title,
                "title_ar",
                Campaign.title_ar,
                "message",
                Campaign.message,
                "message_ar",
                Campaign.message_ar,
                "language",
                recipient.notification_language,
                "link",
                Campaign.link,
            )
        )
        .select_from(recipient)
        .join(
            Campaign,
            (Campaign.id == recipient.campaign_id)
            & (Campaign.merchant_id == recipient.merchant_id),
        )
        .where(
            recipient.merchant_id == merchant_id,
            recipient.customer_id == customer_id,
            recipient.apple_status.in_(
                (RecipientStatus.PROCESSING, RecipientStatus.ACCEPTED)
            ),
            has_promotional_consent(recipient.merchant_id, recipient.customer_id),
            or_(
                Campaign.reward_origin_id.is_(None),
                Merchant.reward_alerts_enabled & still_eligible(),
            ),
            or_(
                ~Campaign.reactivation,
                reactivation_eligible(provider=DeliveryProvider.APPLE),
            ),
            select(Branch.id)
            .where(
                Branch.id == Customer.registration_branch_id,
                Branch.merchant_id == recipient.merchant_id,
                Branch.is_active,
                continuously_covered(
                    recipient.merchant_id, Campaign.started_at, Branch.id
                ),
            )
            .correlate(Customer, recipient, Campaign)
            .exists(),
        )
        .correlate(Customer, Merchant)
        .order_by(recipient.apple_pass_tag.desc())
        .limit(1)
        .scalar_subquery()
    )

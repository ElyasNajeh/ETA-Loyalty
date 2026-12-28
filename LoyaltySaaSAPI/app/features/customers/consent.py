from uuid import UUID

from fastapi import HTTPException
from redis.asyncio import Redis
from redis.exceptions import LockError, RedisError
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.features.customers.model import CustomerMarketingConsent
from app.features.customers.proof import resolve_customer_proof, wallet_profile
from app.features.marketing.model import CampaignRecipient, RecipientStatus


def consent_key(merchant_id: UUID, customer_id: UUID) -> str:
    return (
        f"loyaltysaas:marketing:{settings.APP_ENV}:{merchant_id.hex}:{customer_id.hex}"
    )


async def withdraw(db: AsyncSession, redis: Redis, proof: str) -> None:
    profile = await wallet_profile(db, proof, require_subscription=False)
    if profile is None:
        raise HTTPException(401, "A valid customer proof is required.")
    merchant, customer, consented = profile
    if not consented:
        return
    # Dispatch holds the same bounded lock from its last consent check through the provider request.
    try:
        async with (
            redis.lock(
                consent_key(merchant.id, customer.id), timeout=60, blocking_timeout=2
            ),
            db.begin(),
        ):
            if (
                await resolve_customer_proof(
                    db, proof, merchant.id, lock=True, require_subscription=False
                )
                != customer.id
            ):
                raise HTTPException(401, "A valid customer proof is required.")
            consent = CustomerMarketingConsent
            await db.execute(
                update(consent)
                .where(
                    consent.merchant_id == merchant.id,
                    consent.customer_id == customer.id,
                    consent.granted,
                    consent.withdrawn_at.is_(None),
                )
                .values(withdrawn_at=func.clock_timestamp())
            )
            previous = await db.scalar(
                select(CampaignRecipient.apple_pass_tag)
                .where(
                    CampaignRecipient.merchant_id == merchant.id,
                    CampaignRecipient.customer_id == customer.id,
                    CampaignRecipient.apple_status.in_(
                        (RecipientStatus.PROCESSING, RecipientStatus.ACCEPTED)
                    ),
                )
                .limit(1)
            )
            if previous is not None:
                await db.execute(
                    select(func.wallet_queue_updates(merchant.id, customer.id, True))
                )
    except (LockError, RedisError):
        raise HTTPException(
            503, "Service temporarily unavailable.", headers={"Retry-After": "3"}
        ) from None

import asyncio
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.branches.model import Branch
from app.features.customers.model import Customer
from app.features.customers.proof import has_promotional_consent
from app.features.subscriptions.access import covered
from app.features.wallet.google import GoogleError, GoogleWallet
from app.features.wallet.google_service import google_resource_key
from app.features.wallet.model import GoogleClass, GoogleObject


async def review_targets(db: AsyncSession, tenant: UUID, audience) -> list:
    return (
        await db.execute(
            select(
                GoogleObject.id,
                GoogleObject.object_id,
                GoogleObject.update_tag,
                GoogleClass.class_id,
                GoogleObject.updated_at,
            )
            .join(GoogleClass, GoogleClass.id == GoogleObject.class_ref)
            .join(
                Customer,
                (Customer.id == GoogleObject.customer_id)
                & (Customer.merchant_id == tenant),
            )
            .join(
                Branch,
                (Branch.id == Customer.registration_branch_id)
                & (Branch.merchant_id == tenant),
            )
            .where(
                GoogleObject.merchant_id == tenant,
                GoogleObject.customer_id.in_(audience),
                GoogleObject.issued_at.is_not(None),
                GoogleObject.synced_tag == GoogleObject.update_tag,
                GoogleObject.has_users.is_not(True),
                GoogleClass.review_status == "APPROVED",
                Customer.is_active,
                Branch.is_active,
                covered(tenant, Branch.id),
                has_promotional_consent(tenant, Customer.id),
            )
            # Rotate bounded reviews so the same unsaved cards cannot starve older ones.
            .order_by(GoogleObject.updated_at, GoogleObject.id)
            .limit(8)
        )
    ).all()


async def refresh_saved(
    db: AsyncSession, redis: Redis, client: GoogleWallet, tenant: UUID, targets: list
) -> bool:
    async def observe(target):
        identifier, object_id, revision, class_id, snapshot_at = target
        try:
            async with asyncio.timeout(4):
                if not await redis.set(
                    f"{google_resource_key(identifier)}:audience-observation",
                    "1",
                    ex=60,
                    nx=True,
                ):
                    return None
                current = await client.request("GET", f"loyaltyObject/{object_id}")
        except (GoogleError, RedisError, TimeoutError):
            return None
        if (
            current.get("id") == object_id
            and current.get("classId") == class_id
            and type(current.get("hasUsers")) is bool
            and str(current.get("state")).upper() == "ACTIVE"
        ):
            return identifier, revision, snapshot_at, current["hasUsers"]
        return None

    observations = [
        item
        for item in await asyncio.gather(*(observe(target) for target in targets))
        if item
    ]
    if not observations:
        return False
    async with db.begin():
        for identifier, revision, snapshot_at, saved in observations:
            await db.execute(
                update(GoogleObject)
                .where(
                    GoogleObject.id == identifier,
                    GoogleObject.merchant_id == tenant,
                    GoogleObject.update_tag == revision,
                    GoogleObject.synced_tag == revision,
                    GoogleObject.updated_at == snapshot_at,
                )
                .values(has_users=saved, updated_at=func.clock_timestamp())
            )
    return any(saved for *_, saved in observations)

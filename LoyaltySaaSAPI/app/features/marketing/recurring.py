from datetime import datetime, timedelta
from typing import TypeVar

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.business_time import BUSINESS_ZONE
from app.features.marketing import service
from app.features.marketing.model import (
    BirthdaySchedule,
    DeliveryProvider,
    ReactivationSchedule,
)
from app.features.merchants.model import Merchant
from app.features.subscriptions.access import covered
from app.features.users.model import OWNER_ROLE, User

Schedule = TypeVar("Schedule", BirthdaySchedule, ReactivationSchedule)


async def claim_due(
    db: AsyncSession, model: type[Schedule]
) -> tuple[Schedule | None, datetime | None, bool]:
    apple_blocked = service.apple_blocker() is not None
    google_blocked = service.google_blocker() is not None
    if apple_blocked and google_blocked:
        return None, None, False
    now = await db.scalar(select(func.clock_timestamp()))
    # Lock the merchant before changing its schedule, but keep moving when
    # another transaction holds the lock for the earliest due merchant.
    merchant = await db.scalar(
        select(Merchant)
        .join(model, model.merchant_id == Merchant.id)
        .where(model.enabled, model.next_run_at <= now)
        .order_by(model.next_run_at, model.merchant_id)
        .limit(1)
        .with_for_update(of=Merchant, skip_locked=True)
    )
    if merchant is None:
        return None, None, False
    tenant = merchant.id
    # A settings writer may have committed just before the merchant lock.
    schedule = await db.get(model, tenant, populate_existing=True)
    if schedule is None or not schedule.enabled or schedule.next_run_at > now:
        return None, None, False

    local = now.astimezone(BUSINESS_ZONE)
    send_at = datetime.combine(local.date(), schedule.local_time, BUSINESS_ZONE)
    if send_at > local:
        schedule.next_run_at = send_at
        return None, None, True
    schedule.next_run_at = datetime.combine(
        local.date() + timedelta(days=1), schedule.local_time, BUSINESS_ZONE
    )
    if not (
        merchant.is_active
        and merchant.marketing_enabled
        and (
            schedule.delivery_provider != DeliveryProvider.GOOGLE or not google_blocked
        )
        and (schedule.delivery_provider != DeliveryProvider.APPLE or not apple_blocked)
        and await db.scalar(select(covered(tenant)))
        and await db.scalar(
            select(User.id)
            .where(
                User.id == schedule.owner_id,
                User.merchant_id == tenant,
                User.role_id == OWNER_ROLE,
                User.is_active,
            )
            .with_for_update(read=True)
        )
        and await service.used_today(db, tenant, now) < merchant.marketing_daily_limit
    ):
        return None, None, True

    return schedule, now, True

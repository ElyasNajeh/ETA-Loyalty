from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, literal, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.business_time import BUSINESS_ZONE
from app.features.customers.model import Customer
from app.features.branches.model import Branch
from app.features.marketing import service
from app.features.marketing.audience import birthday_predicate
from app.features.marketing.model import (
    BirthdaySchedule,
    Campaign,
    CampaignRecipient,
    CampaignStatus,
    DeliveryProvider,
    TargetType,
)
from app.features.marketing.schema import (
    AudienceFilters,
    BirthdayScheduleView,
    BirthdaySettings,
    CampaignView,
)
from app.features.merchants.model import Merchant
from app.features.subscriptions.access import covered
from app.features.users.model import OWNER_ROLE, User


async def read(db: AsyncSession, merchant_id: UUID) -> BirthdayScheduleView | None:
    schedule = await db.get(BirthdaySchedule, merchant_id)
    if schedule is None:
        return None
    campaign = await db.scalar(
        select(Campaign)
        .where(
            Campaign.merchant_id == merchant_id,
            Campaign.birthday_occurrence.is_not(None),
        )
        .order_by(Campaign.created_at.desc(), Campaign.id.desc())
        .limit(1)
    )
    executions = await service.with_counts(
        db, [CampaignView.model_validate(campaign)] if campaign else [], merchant_id
    )
    return BirthdayScheduleView(
        **BirthdaySettings.model_validate(schedule, from_attributes=True).model_dump(),
        next_run_at=schedule.next_run_at if schedule.enabled else None,
        last_execution=executions[0] if executions else None,
    )


async def save(
    db: AsyncSession,
    merchant_id: UUID,
    owner_id: UUID,
    data: BirthdaySettings,
) -> None:
    now = await db.scalar(select(func.clock_timestamp()))
    local = now.astimezone(BUSINESS_ZONE)
    next_run = datetime.combine(local.date(), data.local_time, BUSINESS_ZONE)
    schedule = await db.get(BirthdaySchedule, merchant_id)
    values = data.model_dump()
    if schedule is None:
        db.add(
            BirthdaySchedule(
                merchant_id=merchant_id,
                owner_id=owner_id,
                next_run_at=next_run,
                **values,
            )
        )
    else:
        for name, value in values.items():
            setattr(schedule, name, value)
        schedule.owner_id = owner_id
        schedule.next_run_at = next_run


async def enqueue_due(db: AsyncSession) -> bool:
    apple_blocked = service.apple_blocker() is not None
    google_blocked = service.google_blocker() is not None
    if apple_blocked and google_blocked:
        return False
    now = await db.scalar(select(func.clock_timestamp()))
    tenant = await db.scalar(
        select(BirthdaySchedule.merchant_id)
        .where(BirthdaySchedule.enabled, BirthdaySchedule.next_run_at <= now)
        .order_by(BirthdaySchedule.next_run_at, BirthdaySchedule.merchant_id)
        .limit(1)
    )
    if tenant is None:
        return False
    # Keep the same lock order as owner writes and manual campaign scheduling.
    merchant = await db.scalar(
        select(Merchant).where(Merchant.id == tenant).with_for_update(skip_locked=True)
    )
    if merchant is None:
        return False
    schedule = await db.get(BirthdaySchedule, tenant)
    if schedule is None or not schedule.enabled or schedule.next_run_at > now:
        return False

    local = now.astimezone(BUSINESS_ZONE)
    send_at = datetime.combine(local.date(), schedule.local_time, BUSINESS_ZONE)
    if send_at > local:
        schedule.next_run_at = send_at
        return True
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
        return True

    occurrence = local.date() + timedelta(days=schedule.days_before)
    recipient = CampaignRecipient.__table__
    matches = (
        select(Customer.id)
        .join(
            Branch,
            (Branch.id == Customer.registration_branch_id)
            & (Branch.merchant_id == Customer.merchant_id),
        )
        .where(
            Customer.merchant_id == tenant,
            Customer.is_active,
            Branch.is_active,
            covered(tenant, Branch.id),
            birthday_predicate(occurrence, AudienceFilters(birthday="TODAY")),
            service.google_authorized(literal(tenant), Customer.id),
            ~select(recipient.c.customer_id)
            .where(
                recipient.c.merchant_id == tenant,
                recipient.c.customer_id == Customer.id,
                recipient.c.birthday_occurrence == occurrence,
            )
            .exists(),
        )
    )
    if not await db.scalar(select(matches.exists())):
        return True
    campaign = Campaign(
        id=uuid4(),
        merchant_id=tenant,
        created_by_user_id=schedule.owner_id,
        title=schedule.title_en or "Happy birthday",
        title_en=schedule.title_en or "Happy birthday",
        title_ar=schedule.title_ar or "عيد ميلاد سعيد",
        message=schedule.message_en,
        message_en=schedule.message_en,
        message_ar=schedule.message_ar,
        target_type=TargetType.SELECTED_CUSTOMERS,
        birthday_occurrence=occurrence,
        delivery_provider=schedule.delivery_provider,
        status=CampaignStatus.SCHEDULED,
        execution_key=uuid4(),
        scheduled_at=now,
    )
    db.add(campaign)
    await db.flush()
    await db.execute(
        insert(recipient)
        .from_select(
            ["campaign_id", "merchant_id", "customer_id", "birthday_occurrence"],
            matches.with_only_columns(
                literal(campaign.id), literal(tenant), Customer.id, literal(occurrence)
            ),
        )
        .on_conflict_do_nothing()
    )
    service.audit(
        db,
        campaign,
        schedule.owner_id,
        "birthday_scheduled",
        occurrence=occurrence.isoformat(),
    )
    return True

from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import Date, and_, func, literal, or_, select, true
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.business_time import BUSINESS_ZONE
from app.features.branches.model import Branch
from app.features.customers.model import Customer
from app.features.loyalty.model import EarningMode, LoyaltyTransaction
from app.features.marketing import service
from app.features.marketing.audience import effective_activity
from app.features.marketing.model import (
    Campaign,
    CampaignRecipient,
    CampaignStatus,
    DeliveryProvider,
    ReactivationSchedule,
    TargetType,
)
from app.features.marketing.recurring import claim_due
from app.features.marketing.schema import (
    CampaignView,
    ReactivationScheduleView,
    ReactivationSettings,
)
from app.features.subscriptions.access import covered
from app.features.wallet.model import GoogleClass, GoogleObject

# Keep the audience insert and later worker processing independently bounded.
BATCH_SIZE = 500


def _latest_visit():
    tx = LoyaltyTransaction
    return (
        effective_activity(Customer.merchant_id, visits=True)
        .where(
            or_(
                tx.settings_snapshot["earning_mode"].astext.is_distinct_from(
                    EarningMode.MANUAL
                ),
                tx.purchase_amount > 0,
            )
        )
        .order_by(tx.created_at.desc(), tx.id.desc())
        .limit(1)
    )


def _local_date(instant):
    return func.timezone(BUSINESS_ZONE.key, instant).cast(Date)


def enabled(merchant_id):
    return (
        select(ReactivationSchedule.merchant_id)
        .where(
            ReactivationSchedule.merchant_id == merchant_id,
            ReactivationSchedule.enabled,
        )
        .correlate_except(ReactivationSchedule)
        .exists()
    )


def still_eligible(*, provider: DeliveryProvider):
    tx = LoyaltyTransaction
    visit = _latest_visit()
    cycle = func.coalesce(visit.with_only_columns(tx.id).scalar_subquery(), Customer.id)
    anchor = func.coalesce(visit.scalar_subquery(), Customer.created_at)
    return (
        select(ReactivationSchedule.merchant_id)
        .where(
            ReactivationSchedule.merchant_id == Customer.merchant_id,
            ReactivationSchedule.enabled,
            ReactivationSchedule.delivery_provider.in_(
                (provider, DeliveryProvider.BOTH)
            ),
            CampaignRecipient.reactivation_cycle == cycle,
            _local_date(anchor)
            <= _local_date(func.statement_timestamp())
            - ReactivationSchedule.inactivity_days,
        )
        .correlate(Customer, CampaignRecipient)
        .exists()
    )


async def read(db: AsyncSession, merchant_id: UUID) -> ReactivationScheduleView | None:
    schedule = await db.get(ReactivationSchedule, merchant_id)
    if schedule is None:
        return None
    last = await db.scalar(
        select(Campaign)
        .where(
            Campaign.merchant_id == merchant_id,
            Campaign.reactivation,
        )
        .order_by(Campaign.created_at.desc(), Campaign.id.desc())
        .limit(1)
    )
    executions = await service.with_counts(
        db,
        [CampaignView.model_validate(last)] if last else [],
        merchant_id,
    )
    return ReactivationScheduleView(
        **ReactivationSettings.model_validate(
            schedule, from_attributes=True
        ).model_dump(),
        next_run_at=schedule.next_run_at if schedule.enabled else None,
        last_execution=executions[0] if executions else None,
    )


async def save(
    db: AsyncSession, merchant_id: UUID, owner_id: UUID, data: ReactivationSettings
) -> None:
    now = await db.scalar(select(func.clock_timestamp()))
    next_run = datetime.combine(
        now.astimezone(BUSINESS_ZONE).date(), data.local_time, BUSINESS_ZONE
    )
    if next_run <= now:
        next_run = datetime.combine(
            next_run.date() + timedelta(days=1), data.local_time, BUSINESS_ZONE
        )
    values = {**data.model_dump(), "owner_id": owner_id, "next_run_at": next_run}
    schedule = await db.get(ReactivationSchedule, merchant_id)
    if schedule is None:
        db.add(ReactivationSchedule(merchant_id=merchant_id, **values))
    else:
        for name, value in values.items():
            setattr(schedule, name, value)


def _audience(schedule: ReactivationSchedule, now: datetime):
    tx = LoyaltyTransaction
    tenant = schedule.merchant_id
    visit = _latest_visit().with_only_columns(tx.created_at, tx.id).lateral("visit")
    cycle = func.coalesce(visit.c.id, Customer.id)
    anchor = func.coalesce(visit.c.created_at, Customer.created_at)
    due = now.astimezone(BUSINESS_ZONE).date()
    prior = CampaignRecipient.__table__.alias("prior_cycle")
    # A known skip releases the reservation. Rotate those recipients behind
    # untried customers so a backlog of unsaved cards cannot monopolize a batch.
    last_released = (
        select(func.max(prior.c.created_at))
        .join(
            Campaign,
            (Campaign.id == prior.c.campaign_id)
            & (Campaign.merchant_id == prior.c.merchant_id),
        )
        .where(
            prior.c.merchant_id == tenant,
            prior.c.customer_id == Customer.id,
            prior.c.reactivation_cycle.is_(None),
            prior.c.created_at >= anchor,
            Campaign.reactivation,
        )
        .correlate(Customer, visit)
        .scalar_subquery()
    )
    wallet = []
    if (
        schedule.delivery_provider != DeliveryProvider.GOOGLE
        and service.apple_blocker() is None
    ):
        wallet.append(service.apple_registered(literal(tenant), Customer.id))
    if (
        schedule.delivery_provider != DeliveryProvider.APPLE
        and service.google_blocker() is None
    ):
        wallet.append(
            select(GoogleObject.id)
            .join(
                GoogleClass,
                (GoogleClass.id == GoogleObject.class_ref)
                & (GoogleClass.merchant_id == GoogleObject.merchant_id),
            )
            .where(
                GoogleObject.merchant_id == tenant,
                GoogleObject.customer_id == Customer.id,
                GoogleObject.synced_tag.is_not(None),
                GoogleClass.review_status == "APPROVED",
            )
            .exists()
        )
    return (
        select(Customer.id, cycle.label("cycle"))
        .select_from(Customer)
        .join(
            Branch,
            and_(
                Branch.id == Customer.registration_branch_id,
                Branch.merchant_id == tenant,
            ),
        )
        .outerjoin(visit, true())
        .where(
            Customer.merchant_id == tenant,
            Customer.is_active,
            Branch.is_active,
            covered(tenant, Branch.id),
            service.google_authorized(literal(tenant), Customer.id),
            or_(literal(False), *wallet),
            _local_date(anchor) <= due - timedelta(days=schedule.inactivity_days),
            ~select(prior.c.customer_id)
            .where(
                prior.c.merchant_id == tenant,
                prior.c.customer_id == Customer.id,
                prior.c.reactivation_cycle == cycle,
            )
            .exists(),
        )
        .order_by(func.coalesce(last_released, anchor), anchor, Customer.id)
        .limit(BATCH_SIZE)
    )


async def enqueue_due(db: AsyncSession) -> bool:
    schedule, now, advanced = await claim_due(db, ReactivationSchedule)
    if schedule is None or now is None:
        return advanced
    matches = (await db.execute(_audience(schedule, now))).tuples().all()
    if not matches:
        return True
    campaign = Campaign(
        id=uuid4(),
        merchant_id=schedule.merchant_id,
        created_by_user_id=schedule.owner_id,
        title=schedule.title_en or "We miss you!",
        title_en=schedule.title_en or "We miss you!",
        title_ar=schedule.title_ar or "اشتقنالك!",
        message=schedule.message_en,
        message_en=schedule.message_en,
        message_ar=schedule.message_ar,
        target_type=TargetType.SELECTED_CUSTOMERS,
        reactivation=True,
        delivery_provider=schedule.delivery_provider,
        status=CampaignStatus.SCHEDULED,
        execution_key=uuid4(),
        scheduled_at=now,
    )
    db.add(campaign)
    await db.flush()
    recipient = CampaignRecipient.__table__
    await db.execute(
        insert(recipient)
        .values(
            [
                {
                    "campaign_id": campaign.id,
                    "merchant_id": campaign.merchant_id,
                    "customer_id": customer_id,
                    "reactivation_cycle": cycle,
                }
                for customer_id, cycle in matches
            ]
        )
        .on_conflict_do_nothing()
    )
    service.audit(db, campaign, schedule.owner_id, "reactivation_scheduled")
    return True

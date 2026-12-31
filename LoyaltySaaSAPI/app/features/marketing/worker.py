import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from random import uniform
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import LockError, RedisError
from sqlalchemy import case, exists, func, literal, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import log_event
from app.db.database import SessionLocal
from app.features.branches.model import Branch
from app.features.customers.consent import consent_key
from app.features.customers.model import Customer
from app.features.marketing import birthday, reactivation, reward_alerts, service
from app.features.marketing.model import (
    BirthdaySchedule,
    Campaign,
    CampaignRecipient,
    CampaignStatus,
    DeliveryProvider,
    RecipientStatus,
)
from app.features.marketing.provider import Outcome, send_message
from app.features.merchants.model import Merchant
from app.features.subscriptions.access import continuously_covered, covered
from app.features.users.model import OWNER_ROLE, User
from app.features.wallet.google import GoogleWallet
from app.features.wallet.google_service import google_resource_key
from app.features.wallet.model import GoogleClass, GoogleObject, WalletPass

_BATCH_SIZE = 8
_LEASE = timedelta(minutes=5)
_MAX_ATTEMPTS = 5
_RETRYABLE = (RecipientStatus.PENDING, RecipientStatus.PROCESSING)
_UNCONFIRMED = ("GOOGLE_SEND_STARTED", "GOOGLE_RECONCILIATION_PENDING")


@dataclass(frozen=True)
class Claim:
    campaign_id: UUID
    customer_id: UUID
    merchant_id: UUID
    attempt_count: int
    lease: datetime
    reconcile_only: bool


async def start_due(db: AsyncSession) -> bool:
    due = func.coalesce(Campaign.scheduled_at, Campaign.updated_at)
    row = (
        await db.execute(
            select(Campaign.id, Campaign.merchant_id)
            .where(
                Campaign.status == CampaignStatus.SCHEDULED,
                due <= func.statement_timestamp(),
            )
            .order_by(due, Campaign.id)
            .limit(1)
        )
    ).one_or_none()
    if row is None:
        return False
    # All paths that can change the allowance serialize on this merchant row.
    merchant = await db.scalar(
        select(Merchant)
        .where(Merchant.id == row.merchant_id)
        .with_for_update(skip_locked=True)
    )
    if merchant is None:
        return False
    campaign = await db.scalar(
        select(Campaign)
        .where(
            Campaign.id == row.id,
            Campaign.merchant_id == merchant.id,
            Campaign.status == CampaignStatus.SCHEDULED,
            due <= func.statement_timestamp(),
        )
        .with_for_update(skip_locked=True)
    )
    if campaign is None:
        return False
    now = await db.scalar(select(func.clock_timestamp()))
    reason = None
    if not merchant.is_active:
        reason = "MERCHANT_INACTIVE"
    elif not await db.scalar(
        select(continuously_covered(merchant.id, campaign.updated_at))
    ):
        reason = "SUBSCRIPTION_COVERAGE_ENDED"
    elif campaign.target_branch_id is not None and not await db.scalar(
        select(Branch.id).where(
            Branch.merchant_id == merchant.id,
            Branch.id == campaign.target_branch_id,
            Branch.is_active,
            continuously_covered(merchant.id, campaign.updated_at, Branch.id),
        )
    ):
        reason = "BRANCH_COVERAGE_ENDED"
    elif not merchant.marketing_enabled:
        reason = "MARKETING_DISABLED"
    elif campaign.reward_origin_id is not None and not merchant.reward_alerts_enabled:
        reason = "REWARD_ALERTS_DISABLED"
    elif campaign.birthday_occurrence is not None and not await db.scalar(
        select(BirthdaySchedule.enabled).where(
            BirthdaySchedule.merchant_id == merchant.id
        )
    ):
        reason = "BIRTHDAY_AUTOMATION_DISABLED"
    elif campaign.reactivation and not await db.scalar(
        select(reactivation.enabled(merchant.id))
    ):
        reason = "REACTIVATION_INELIGIBLE"
    elif not await db.scalar(
        select(User.id)
        .where(
            User.id == campaign.created_by_user_id,
            User.merchant_id == merchant.id,
            User.role_id == OWNER_ROLE,
            User.is_active,
        )
        .with_for_update(read=True)
    ):
        reason = "CREATOR_NO_LONGER_AUTHORIZED"
    elif (
        campaign.reward_origin_id is None
        and await service.used_today(db, merchant.id, now)
        >= merchant.marketing_daily_limit
    ):
        reason = "DAILY_LIMIT_REACHED"
    if reason is not None:
        campaign.status = CampaignStatus.FAILED
        campaign.completed_at = now
        campaign.last_error = reason
        await service.skip_unstarted_reactivation(db, campaign, reason)
        service.audit(db, campaign, None, "campaign_blocked", reason=reason)
    else:
        campaign.status = CampaignStatus.SENDING
        campaign.started_at = now
        await service.materialize(db, campaign, now)
        service.audit(db, campaign, None, "campaign_started")
    return True


def _reason(provider_enabled: bool, *, apple: bool = False):
    common = (
        (Merchant.is_active.is_(False), "MERCHANT_INACTIVE"),
        (~covered(Merchant.id), "SUBSCRIPTION_COVERAGE_ENDED"),
        (
            ~continuously_covered(Merchant.id, Campaign.started_at),
            "SUBSCRIPTION_COVERAGE_ENDED",
        ),
        (
            (~Branch.is_active)
            | (~continuously_covered(Merchant.id, Campaign.started_at, Branch.id)),
            "BRANCH_COVERAGE_ENDED",
        ),
        (Merchant.marketing_enabled.is_(False), "MARKETING_DISABLED"),
        (
            Campaign.birthday_occurrence.is_not(None)
            & ~exists().where(
                BirthdaySchedule.merchant_id == Merchant.id,
                BirthdaySchedule.enabled,
            ),
            "BIRTHDAY_AUTOMATION_DISABLED",
        ),
        (Customer.is_active.is_(False), "CUSTOMER_INACTIVE"),
        (
            Campaign.reactivation
            & ~reactivation.still_eligible(
                provider=DeliveryProvider.APPLE if apple else DeliveryProvider.GOOGLE
            ),
            "REACTIVATION_INELIGIBLE",
        ),
        (
            Campaign.reward_origin_id.is_not(None) & ~Merchant.reward_alerts_enabled,
            "REWARD_ALERTS_DISABLED",
        ),
        (
            Campaign.reward_origin_id.is_not(None) & ~reward_alerts.still_eligible(),
            "REWARD_NO_LONGER_ELIGIBLE",
        ),
        (
            ~exists().where(
                User.id == Campaign.created_by_user_id,
                User.merchant_id == Campaign.merchant_id,
                User.role_id == OWNER_ROLE,
                User.is_active,
            ),
            "CREATOR_NO_LONGER_AUTHORIZED",
        ),
        (
            ~service.google_authorized(Merchant.id, Customer.id),
            "MARKETING_AUTHORIZATION_REQUIRED",
        ),
    )
    if apple:
        blocker = service.apple_blocker()
        return case(
            *common,
            (literal(blocker is not None), literal(blocker)),
            (
                ~service.apple_registered(Merchant.id, Customer.id),
                "APPLE_PASS_NOT_REGISTERED",
            ),
        )
    return case(
        *common,
        (literal(not provider_enabled), "GOOGLE_WALLET_DISABLED"),
        (
            literal(not settings.GOOGLE_PROMOTIONAL_DELIVERY_ENABLED),
            "GOOGLE_PROMOTIONS_DISABLED",
        ),
        (GoogleObject.id.is_(None), "GOOGLE_OBJECT_MISSING"),
        (GoogleObject.synced_tag.is_(None), "GOOGLE_OBJECT_SYNC_PENDING"),
        (
            GoogleClass.review_status.is_distinct_from("APPROVED"),
            "GOOGLE_CLASS_NOT_APPROVED",
        ),
    )


def _recipient_query(*fields):
    item = CampaignRecipient
    return (
        select(*fields)
        .select_from(item)
        .join(
            Campaign,
            (Campaign.id == item.campaign_id)
            & (Campaign.merchant_id == item.merchant_id),
        )
        .join(Merchant, Merchant.id == item.merchant_id)
        .join(
            Customer,
            (Customer.id == item.customer_id)
            & (Customer.merchant_id == item.merchant_id),
        )
        .join(
            Branch,
            (Branch.id == Customer.registration_branch_id)
            & (Branch.merchant_id == item.merchant_id),
        )
        .outerjoin(
            GoogleObject,
            (GoogleObject.customer_id == item.customer_id)
            & (GoogleObject.merchant_id == item.merchant_id),
        )
        .outerjoin(GoogleClass, GoogleClass.id == GoogleObject.class_ref)
        .where(Campaign.status == CampaignStatus.SENDING)
    )


async def claim_recipients(
    db: AsyncSession, provider_enabled: bool
) -> tuple[list[Claim], int]:
    item = CampaignRecipient
    candidates = (
        _recipient_query(
            item.campaign_id,
            item.customer_id,
            item.merchant_id,
            item.google_status,
            item.last_error,
            _reason(provider_enabled).label("reason"),
        )
        .where(
            item.google_status.in_(_RETRYABLE),
            item.next_attempt_at <= func.statement_timestamp(),
        )
        .order_by(
            item.next_attempt_at,
            item.campaign_id,
            item.customer_id,
        )
        .limit(_BATCH_SIZE)
        .with_for_update(of=item, skip_locked=True)
        .cte("candidates")
    )
    reconcile = (
        candidates.c.google_status == RecipientStatus.PROCESSING
    ) & func.coalesce(
        candidates.c.last_error.in_(_UNCONFIRMED),
        False,
    )
    exhausted = (item.attempt_count >= _MAX_ATTEMPTS) & ~reconcile
    eligible = candidates.c.reason.is_(None) & ~exhausted
    status_type = item.__table__.c.google_status.type
    rows = (
        (
            await db.execute(
                update(item)
                .where(
                    item.campaign_id == candidates.c.campaign_id,
                    item.customer_id == candidates.c.customer_id,
                    item.merchant_id == candidates.c.merchant_id,
                )
                .values(
                    google_status=case(
                        (eligible, literal(RecipientStatus.PROCESSING, status_type)),
                        (
                            reconcile | exhausted,
                            literal(RecipientStatus.FAILED, status_type),
                        ),
                        else_=literal(RecipientStatus.SKIPPED, status_type),
                    ),
                    last_error=case(
                        (eligible & reconcile, item.last_error),
                        (eligible, None),
                        (reconcile, "GOOGLE_OUTCOME_UNKNOWN"),
                        (exhausted, "GOOGLE_ATTEMPTS_EXHAUSTED"),
                        else_=candidates.c.reason,
                    ),
                    attempt_count=item.attempt_count
                    + case((eligible & ~reconcile, 1), else_=0),
                    next_attempt_at=case((eligible, func.clock_timestamp() + _LEASE)),
                )
                .returning(
                    item.campaign_id,
                    item.customer_id,
                    item.merchant_id,
                    item.attempt_count,
                    item.next_attempt_at.label("lease"),
                    reconcile.label("reconcile_only"),
                    eligible.label("eligible"),
                )
                .execution_options(synchronize_session=False)
            )
        )
        .mappings()
        .all()
    )
    claims = [
        Claim(
            row.campaign_id,
            row.customer_id,
            row.merchant_id,
            row.attempt_count,
            row.lease,
            row.reconcile_only,
        )
        for row in rows
        if row.eligible
    ]
    return claims, len(rows)


def _owned(claim: Claim):
    return (
        CampaignRecipient.campaign_id == claim.campaign_id,
        CampaignRecipient.customer_id == claim.customer_id,
        CampaignRecipient.merchant_id == claim.merchant_id,
        CampaignRecipient.google_status == RecipientStatus.PROCESSING,
        CampaignRecipient.next_attempt_at == claim.lease,
    )


async def _preflight(db: AsyncSession, claim: Claim):
    return (
        await db.execute(
            _recipient_query(
                Campaign.title,
                Campaign.message,
                Campaign.title_ar,
                Campaign.message_ar,
                Campaign.link,
                CampaignRecipient.notification_language,
                GoogleObject.id.label("target"),
                GoogleObject.object_id,
                GoogleClass.class_id,
                _reason(True).label("reason"),
            ).where(
                *_owned(claim),
                CampaignRecipient.next_attempt_at > func.clock_timestamp(),
            )
        )
    ).one_or_none()


async def _finish(claim: Claim, result: Outcome) -> None:
    status, reason, delay = result.status, result.reason, result.retry_after
    if status == RecipientStatus.PENDING and (
        claim.attempt_count >= _MAX_ATTEMPTS or claim.reconcile_only
    ):
        status, delay = RecipientStatus.FAILED, None
    elif delay is not None:
        seconds = max(delay, 5 * 2 ** max(0, claim.attempt_count - 1)) + uniform(0, 2.5)
        delay = timedelta(seconds=seconds)
    async with SessionLocal.begin() as db:
        updated = await db.execute(
            update(CampaignRecipient)
            .where(*_owned(claim))
            .values(
                google_status=status,
                last_error=reason,
                next_attempt_at=func.clock_timestamp() + delay if delay else None,
                accepted_at=func.clock_timestamp()
                if status == RecipientStatus.ACCEPTED
                else None,
            )
        )
    if updated.rowcount:
        log_event(
            logging.INFO,
            "google_campaign_recipient_result",
            campaign_id=str(claim.campaign_id),
            status=status.value,
            reason=reason,
            attempt=claim.attempt_count,
        )


async def _attempt(claim: Claim, client: GoogleWallet, redis: Redis) -> Outcome | None:
    async with SessionLocal.begin() as db:
        row = await _preflight(db, claim)
    if row is None:
        return None
    if row.reason:
        return (
            Outcome(RecipientStatus.FAILED, "GOOGLE_OUTCOME_UNKNOWN")
            if claim.reconcile_only
            else Outcome(RecipientStatus.SKIPPED, row.reason)
        )
    lock = redis.lock(google_resource_key(row.target), timeout=120, blocking_timeout=2)
    if not await lock.acquire():
        raise LockError("Google resource is busy.")
    try:

        async def allow_send() -> bool | str:
            async with SessionLocal.begin() as db:
                checked = await _preflight(db, claim)
                if checked is None or checked.reason:
                    return (
                        checked.reason
                        if checked is not None and checked.reason
                        else False
                    )
                # The provider has just confirmed this exact active object is saved.
                await db.execute(
                    update(GoogleObject)
                    .where(
                        GoogleObject.id == row.target,
                        GoogleObject.merchant_id == claim.merchant_id,
                        GoogleObject.has_users.is_not(True),
                    )
                    .values(has_users=True)
                )
                since = func.statement_timestamp() - timedelta(hours=24)
                previous = await db.scalar(
                    select(func.count())
                    .select_from(CampaignRecipient)
                    .where(
                        CampaignRecipient.merchant_id == claim.merchant_id,
                        CampaignRecipient.customer_id == claim.customer_id,
                        or_(
                            CampaignRecipient.accepted_at >= since,
                            (
                                CampaignRecipient.last_error.in_(
                                    (*_UNCONFIRMED, "GOOGLE_OUTCOME_UNKNOWN")
                                )
                                & (CampaignRecipient.updated_at >= since)
                            ),
                        ),
                    )
                )
                if previous >= 3:
                    return "GOOGLE_NOTIFICATION_QUOTA"
                marked = await db.scalar(
                    update(CampaignRecipient)
                    .where(*_owned(claim))
                    .values(
                        last_error="GOOGLE_SEND_STARTED",
                    )
                    .returning(CampaignRecipient.customer_id)
                )
                return marked is not None

        outcome = await send_message(
            client,
            class_id=row.class_id,
            object_id=row.object_id,
            campaign_id=claim.campaign_id,
            title=row.title,
            body=row.message,
            title_ar=row.title_ar,
            body_ar=row.message_ar,
            language=row.notification_language,
            link=row.link,
            reconcile_only=claim.reconcile_only,
            allow_send=allow_send,
        )
        if outcome.reason == "GOOGLE_PASS_NOT_SAVED_OR_ACTIVE":
            # Drop a stale positive observation under the same object lock as sync.
            async with SessionLocal.begin() as db:
                await db.execute(
                    update(GoogleObject)
                    .where(
                        GoogleObject.id == row.target,
                        GoogleObject.merchant_id == claim.merchant_id,
                        GoogleObject.customer_id == claim.customer_id,
                        GoogleObject.has_users.is_(True),
                    )
                    .values(has_users=None, updated_at=func.clock_timestamp())
                )
        await _finish(claim, outcome)
        return None
    finally:
        try:
            await lock.release()
        except RedisError:
            log_event(logging.WARNING, "marketing_resource_lock_release_failed")


async def process(
    claim: Claim, client: GoogleWallet, redis: Redis, slots: asyncio.Semaphore
) -> None:
    async with slots:
        try:
            async with asyncio.timeout(32):
                async with redis.lock(
                    consent_key(claim.merchant_id, claim.customer_id),
                    timeout=60,
                    blocking_timeout=2,
                ):
                    outcome = await _attempt(claim, client, redis)
        except (RedisError, LockError):
            outcome = Outcome(
                RecipientStatus.PENDING, "GOOGLE_COORDINATION_UNAVAILABLE", 15
            )
        except TimeoutError:
            log_event(
                logging.WARNING,
                "google_campaign_recipient_timeout",
                campaign_id=str(claim.campaign_id),
                attempt=claim.attempt_count,
            )
            # Leave the claim for a read-only reconciliation because the POST may have been accepted.
            return
    if outcome is not None:
        await _finish(claim, outcome)


async def complete_campaigns(db: AsyncSession) -> None:
    pending = exists().where(
        CampaignRecipient.campaign_id == Campaign.id,
        CampaignRecipient.merchant_id == Campaign.merchant_id,
        or_(
            CampaignRecipient.google_status.in_(_RETRYABLE),
            CampaignRecipient.apple_status.in_(_RETRYABLE),
        ),
    )
    completed = (
        select(Campaign.id)
        .where(
            Campaign.status == CampaignStatus.SENDING,
            ~pending,
        )
        .order_by(Campaign.id)
        .limit(50)
        .with_for_update(skip_locked=True)
    )
    finished = await db.scalars(
        update(Campaign)
        .where(Campaign.id.in_(completed))
        .values(status=CampaignStatus.COMPLETED, completed_at=func.clock_timestamp())
        .returning(case((Campaign.reactivation, Campaign.id)))
    )
    reactivation_ids = [value for value in finished if value is not None]
    if reactivation_ids:
        # A skipped provider never delivered. Keep accepted and uncertain attempts
        # reserved, including a staged Apple offer which a device could have fetched.
        item = CampaignRecipient
        await db.execute(
            update(item)
            .where(
                item.campaign_id.in_(reactivation_ids),
                item.reactivation_cycle.is_not(None),
                item.apple_pass_tag.is_(None),
                or_(
                    item.google_status.is_(None),
                    item.google_status == RecipientStatus.SKIPPED,
                ),
            )
            .values(reactivation_cycle=None)
        )


async def stage_apple_updates(db: AsyncSession) -> bool:
    recipient = CampaignRecipient
    blocker = service.apple_blocker()
    if blocker:
        blocked = (
            select(recipient.campaign_id, recipient.customer_id)
            .where(recipient.apple_status.in_(_RETRYABLE))
            .order_by(recipient.campaign_id, recipient.customer_id)
            .limit(_BATCH_SIZE)
            .with_for_update(skip_locked=True)
        ).subquery()
        result = await db.execute(
            update(recipient)
            .where(
                recipient.campaign_id == blocked.c.campaign_id,
                recipient.customer_id == blocked.c.customer_id,
            )
            .values(apple_status=RecipientStatus.SKIPPED, apple_skip_reason=blocker)
        )
        return bool(result.rowcount)
    earlier = recipient.__table__.alias("queued_apple_offer")
    active = exists().where(
        earlier.c.merchant_id == recipient.merchant_id,
        earlier.c.customer_id == recipient.customer_id,
        earlier.c.apple_status == RecipientStatus.PROCESSING,
    )
    rows = (
        await db.execute(
            _recipient_query(
                recipient,
                _reason(True, apple=True).label("reason"),
                Campaign.reward_origin_id,
            )
            .where(recipient.apple_status == RecipientStatus.PENDING, ~active)
            .order_by(Campaign.started_at, recipient.campaign_id, recipient.customer_id)
            .limit(_BATCH_SIZE)
            .with_for_update(of=recipient, skip_locked=True)
        )
    ).all()
    changed = False
    for row, reason, reward_origin in rows:
        if reason:
            row.apple_status = RecipientStatus.SKIPPED
            row.apple_skip_reason = reason
            changed = True
            continue
        target = await db.scalar(
            select(WalletPass)
            .where(
                WalletPass.merchant_id == row.merchant_id,
                WalletPass.customer_id == row.customer_id,
            )
            .with_for_update(skip_locked=True)
        )
        if target is None or await db.scalar(
            select(active).where(
                recipient.campaign_id == row.campaign_id,
                recipient.customer_id == row.customer_id,
            )
        ):
            continue
        if reward_origin is not None:
            sent = await db.scalar(
                select(func.count())
                .select_from(recipient)
                .join(
                    Campaign,
                    (Campaign.id == recipient.campaign_id)
                    & (Campaign.merchant_id == recipient.merchant_id),
                )
                .where(
                    recipient.merchant_id == row.merchant_id,
                    recipient.customer_id == row.customer_id,
                    recipient.apple_pass_tag.is_not(None),
                    Campaign.reward_origin_id.is_not(None),
                    recipient.updated_at
                    >= func.statement_timestamp() - timedelta(hours=24),
                )
            )
            if sent >= 3:
                row.apple_status = RecipientStatus.SKIPPED
                row.apple_skip_reason = "APPLE_PASS_LIMIT_REACHED"
                changed = True
                continue
        await db.execute(
            select(func.wallet_queue_updates(row.merchant_id, row.customer_id, True))
        )
        await db.refresh(target, ["update_tag"])
        row.apple_pass_tag = target.update_tag
        row.apple_status = RecipientStatus.PROCESSING
        await db.flush()
        changed = True
    return changed


async def run_campaigns(
    stop: asyncio.Event, client: GoogleWallet | None = None, redis: Redis | None = None
) -> None:
    slots = asyncio.Semaphore(4)
    while not stop.is_set():
        try:
            async with SessionLocal.begin() as db:
                birthday_queued = await birthday.enqueue_due(db)
            async with SessionLocal.begin() as db:
                started = await start_due(db)
            async with SessionLocal.begin() as db:
                reactivation_queued = await reactivation.enqueue_due(db)
            async with SessionLocal.begin() as db:
                claims, changed = await claim_recipients(db, client is not None)
            async with SessionLocal.begin() as db:
                apple_changed = await stage_apple_updates(db)
            if claims and client is not None and redis is not None:
                outcomes = await asyncio.gather(
                    *(process(row, client, redis, slots) for row in claims),
                    return_exceptions=True,
                )
                for outcome in outcomes:
                    if isinstance(outcome, Exception):
                        log_event(
                            logging.ERROR,
                            "marketing_recipient_processing_failed",
                            error=type(outcome).__name__,
                        )
            async with SessionLocal.begin() as db:
                await complete_campaigns(db)
            if (
                birthday_queued
                or reactivation_queued
                or started
                or changed
                or apple_changed
            ):
                continue
        except (SQLAlchemyError, OSError) as exc:
            log_event(
                logging.WARNING, "marketing_poll_failed", error=type(exc).__name__
            )
        try:
            await asyncio.wait_for(stop.wait(), timeout=2)
        except TimeoutError:
            pass

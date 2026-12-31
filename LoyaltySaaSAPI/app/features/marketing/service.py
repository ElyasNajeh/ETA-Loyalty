from datetime import datetime, time, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import ColumnElement, case, delete, exists, func, literal, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.features.audit.service import record
from app.features.branches.model import Branch
from app.features.customers.model import Customer, CustomerMarketingConsent
from app.features.customers.proof import has_promotional_consent
from app.features.marketing.audience import criteria
from app.features.marketing.model import (
    Campaign,
    CampaignRecipient,
    CampaignStatus,
    DeliveryProvider,
    RecipientStatus,
    TargetType,
)
from app.features.marketing.schema import (
    AudienceFilters,
    AudienceInput,
    AudiencePreview,
    CampaignDetail,
    CampaignEdit,
    CampaignFilters,
    CampaignInput,
    CampaignView,
    MarketingPolicy,
    PolicyPatch,
    SubmitCampaign,
    WalletOperationCounts,
)
from app.features.merchants.model import Merchant
from app.features.merchants.schema import WorkspaceDisplayName
from app.features.rewards.model import Reward
from app.features.subscriptions.access import covered
from app.features.wallet.model import (
    GoogleClass,
    GoogleObject,
    WalletPass,
    WalletRegistration,
)
from app.features.wallet.proximity import BUSINESS_ZONE
from app.shared.bilingual import bilingual_values, translated_search, translated_sort
from app.shared.crud import update
from app.shared.pagination import PaginatedResponse, paginate


class CampaignRule(HTTPException):
    def __init__(self, code: str, message: str, *, status: int = 409):
        super().__init__(status, {"code": code, "message": message})


def google_authorized(
    merchant_id: ColumnElement, customer_id: ColumnElement
) -> ColumnElement[bool]:
    return has_promotional_consent(merchant_id, customer_id)


def _notification_language(tenant: UUID, customer_id):
    return (
        select(CustomerMarketingConsent.language)
        .where(
            CustomerMarketingConsent.merchant_id == tenant,
            CustomerMarketingConsent.customer_id == customer_id,
            CustomerMarketingConsent.granted,
            CustomerMarketingConsent.withdrawn_at.is_(None),
        )
        .scalar_subquery()
    )


def google_blocker() -> str | None:
    if not settings.GOOGLE_WALLET_ENABLED:
        return "GOOGLE_WALLET_DISABLED"
    return (
        None
        if settings.GOOGLE_PROMOTIONAL_DELIVERY_ENABLED
        else "GOOGLE_PROMOTIONS_DISABLED"
    )


def apple_blocker() -> str | None:
    if not settings.APPLE_WALLET_ENABLED or not settings.APPLE_APNS_ENABLED:
        return "APPLE_WALLET_DISABLED"
    if not settings.APPLE_PROMOTIONAL_DELIVERY_ENABLED:
        return "APPLE_PROMOTIONS_DISABLED"
    return None


def apple_registered(merchant_id, customer_id):
    return exists().where(
        WalletPass.merchant_id == merchant_id,
        WalletPass.customer_id == customer_id,
        WalletRegistration.pass_id == WalletPass.id,
    )


def day_window(instant: datetime) -> tuple[datetime, datetime]:
    day = instant.astimezone(BUSINESS_ZONE).date()
    start = datetime.combine(day, time.min, BUSINESS_ZONE).astimezone(timezone.utc)
    end = datetime.combine(day + timedelta(days=1), time.min, BUSINESS_ZONE).astimezone(
        timezone.utc
    )
    return start, end


async def used_today(db: AsyncSession, tenant: UUID, instant: datetime) -> int:
    start, end = day_window(instant)
    return (
        await db.scalar(
            select(func.count())
            .select_from(Campaign)
            .where(
                Campaign.merchant_id == tenant,
                Campaign.reward_origin_id.is_(None),
                Campaign.started_at >= start,
                Campaign.started_at < end,
            )
        )
        or 0
    )


async def policy(db: AsyncSession, merchant: Merchant) -> MarketingPolicy:
    now = await db.scalar(select(func.clock_timestamp()))
    used = await used_today(db, merchant.id, now)
    return MarketingPolicy(
        marketing_enabled=merchant.marketing_enabled,
        marketing_daily_limit=merchant.marketing_daily_limit,
        remaining_today=max(0, merchant.marketing_daily_limit - used),
        business_timezone=BUSINESS_ZONE.key,
        google_wallet_enabled=settings.GOOGLE_WALLET_ENABLED,
        google_delivery_blocker=google_blocker(),
        apple_marketing_supported=True,
        apple_delivery_blocker=apple_blocker(),
        reward_alerts_enabled=merchant.reward_alerts_enabled,
        apple_balance_notifications=settings.APPLE_WALLET_ENABLED
        and settings.APPLE_APNS_ENABLED
        and settings.APPLE_WALLET_BALANCE_NOTIFICATIONS,
        google_balance_notifications=settings.GOOGLE_WALLET_ENABLED
        and settings.GOOGLE_WALLET_BALANCE_NOTIFICATIONS,
    )


async def change_policy(
    db: AsyncSession, merchant: Merchant, admin_id: UUID, data: PolicyPatch
) -> MarketingPolicy:
    changes = {
        key: value
        for key, value in data.model_dump(exclude_unset=True).items()
        if getattr(merchant, key) != value
    }
    if changes:
        previous = {key: getattr(merchant, key) for key in changes}
        await update(
            db, merchant, changes, allowed_fields=PolicyPatch.model_fields.keys()
        )
        record(
            db,
            actor_user_id=admin_id,
            merchant_id=merchant.id,
            branch_id=None,
            action="marketing.policy_updated",
            entity_type="merchant",
            entity_id=merchant.id,
            details={"previous": previous, "changes": changes},
        )
    return await policy(db, merchant)


def audit(
    db: AsyncSession, campaign: Campaign, actor_id: UUID | None, action: str, **details
) -> None:
    record(
        db,
        actor_user_id=actor_id,
        merchant_id=campaign.merchant_id,
        branch_id=campaign.target_branch_id,
        action=f"marketing.{action}",
        entity_type="marketing_campaign",
        entity_id=campaign.id,
        details=details,
    )


async def scoped_campaign(
    db: AsyncSession, tenant: UUID, campaign_id: UUID, *, lock: bool = False
) -> Campaign:
    query = select(Campaign).where(
        Campaign.merchant_id == tenant, Campaign.id == campaign_id
    )
    campaign = await db.scalar(query.with_for_update() if lock else query)
    if campaign is None:
        raise HTTPException(404, "Campaign not found.")
    return campaign


async def validate_target(db: AsyncSession, tenant: UUID, data: AudienceInput) -> None:
    filters = data.audience_filters
    branch_ids = set(filters.branch_ids if filters else ())
    if data.target_branch_id:
        branch_ids.add(data.target_branch_id)
    if branch_ids and await db.scalar(
        select(func.count())
        .select_from(Branch)
        .where(
            Branch.merchant_id == tenant,
            Branch.id.in_(branch_ids),
        )
    ) != len(branch_ids):
        raise HTTPException(404, "One or more selected branches were not found.")
    if (
        filters
        and filters.eligible_reward_id is not None
        and await db.scalar(
            select(Reward.id).where(
                Reward.merchant_id == tenant,
                Reward.id == filters.eligible_reward_id,
            )
        )
        is None
    ):
        raise HTTPException(404, "Reward not found.")
    if data.selected_customer_ids:
        found = await db.scalar(
            select(func.count())
            .select_from(Customer)
            .where(
                Customer.merchant_id == tenant,
                Customer.id.in_(data.selected_customer_ids),
            )
        )
        if found != len(data.selected_customer_ids):
            raise HTTPException(404, "One or more selected customers were not found.")


async def _replace_selection(
    db: AsyncSession, campaign: Campaign, ids: list[UUID]
) -> None:
    await db.execute(
        delete(CampaignRecipient).where(
            CampaignRecipient.merchant_id == campaign.merchant_id,
            CampaignRecipient.campaign_id == campaign.id,
        )
    )
    if ids:
        await db.execute(
            insert(CampaignRecipient),
            [
                {
                    "campaign_id": campaign.id,
                    "merchant_id": campaign.merchant_id,
                    "customer_id": cid,
                }
                for cid in ids
            ],
        )


async def create(
    db: AsyncSession, tenant: UUID, actor_id: UUID, data: CampaignInput
) -> CampaignDetail:
    await validate_target(db, tenant, data)
    fields = bilingual_values(
        data.model_dump(exclude={"selected_customer_ids", "audience_filters"}),
        required=("title", "message"),
    )
    if data.audience_filters:
        fields["audience_filters"] = data.audience_filters.model_dump(
            mode="json", exclude_none=True
        )
    campaign = Campaign(merchant_id=tenant, created_by_user_id=actor_id, **fields)
    db.add(campaign)
    await db.flush()
    if data.selected_customer_ids:
        await _replace_selection(db, campaign, data.selected_customer_ids)
    audit(db, campaign, actor_id, "draft_created")
    return CampaignDetail.model_validate(campaign).model_copy(
        update={"selected_customer_ids": data.selected_customer_ids}
    )


def _future(value: datetime | None, now: datetime) -> datetime | None:
    if value is None:
        return None
    value = value.astimezone(timezone.utc)
    if value <= now:
        raise CampaignRule(
            "SCHEDULE_IN_PAST", "The scheduled time must be in the future.", status=422
        )
    return value


async def edit(
    db: AsyncSession, campaign: Campaign, actor_id: UUID, data: CampaignEdit
) -> CampaignDetail:
    if campaign.status not in {CampaignStatus.DRAFT, CampaignStatus.SCHEDULED}:
        raise CampaignRule(
            "CAMPAIGN_IMMUTABLE", "Only a draft or scheduled campaign can be edited."
        )
    await validate_target(db, campaign.merchant_id, data)
    fields = bilingual_values(
        data.model_dump(
            exclude={"selected_customer_ids", "scheduled_at", "audience_filters"}
        ),
        required=("title", "message"),
    )
    fields["audience_filters"] = (
        data.audience_filters.model_dump(mode="json", exclude_none=True)
        if data.audience_filters
        else None
    )
    if "name" not in data.model_fields_set:
        fields.pop("name")
    if "delivery_provider" not in data.model_fields_set:
        fields.pop("delivery_provider")
    if data.scheduled_at is not None:
        if campaign.status != CampaignStatus.SCHEDULED:
            raise CampaignRule(
                "CAMPAIGN_NOT_SCHEDULED",
                "Schedule the draft through the submission endpoint.",
            )
        fields["scheduled_at"] = _future(
            data.scheduled_at, await db.scalar(select(func.clock_timestamp()))
        )
    await update(db, campaign, fields, allowed_fields=fields.keys())
    await _replace_selection(db, campaign, data.selected_customer_ids)
    audit(db, campaign, actor_id, "campaign_edited")
    return CampaignDetail.model_validate(campaign).model_copy(
        update={"selected_customer_ids": data.selected_customer_ids}
    )


async def submit(
    db: AsyncSession,
    campaign: Campaign,
    merchant: Merchant,
    actor_id: UUID,
    data: SubmitCampaign,
) -> CampaignView:
    requested = (
        data.scheduled_at.astimezone(timezone.utc)
        if data.scheduled_at is not None
        else None
    )
    if campaign.execution_key == data.idempotency_key:
        if campaign.scheduled_at != requested:
            raise CampaignRule(
                "IDEMPOTENCY_KEY_REUSED", "Use a new key for a different schedule."
            )
        return (
            await with_counts(db, [CampaignView.model_validate(campaign)], merchant.id)
        )[0]
    if campaign.status != CampaignStatus.DRAFT:
        raise CampaignRule(
            "CAMPAIGN_NOT_DRAFT", "Only a draft campaign can be submitted."
        )
    if not merchant.marketing_enabled:
        raise CampaignRule(
            "MARKETING_DISABLED", "Marketing is disabled for this merchant."
        )
    now = await db.scalar(select(func.clock_timestamp()))
    fields = {
        "status": CampaignStatus.SCHEDULED,
        "scheduled_at": _future(requested, now),
        "execution_key": data.idempotency_key,
    }
    if (
        requested is None
        and await used_today(db, merchant.id, now) >= merchant.marketing_daily_limit
    ):
        raise CampaignRule(
            "DAILY_LIMIT_REACHED", "The daily campaign allowance is exhausted."
        )
    try:
        await update(db, campaign, fields, allowed_fields=fields.keys())
    except IntegrityError as exc:
        if (
            getattr(exc.orig.__cause__, "constraint_name", None)
            == "uq_marketing_execution_key"
        ):
            raise CampaignRule(
                "IDEMPOTENCY_KEY_REUSED", "This submission key is already in use."
            ) from None
        raise
    audit(
        db,
        campaign,
        actor_id,
        "campaign_scheduled" if requested else "campaign_submitted",
    )
    return CampaignView.model_validate(campaign)


async def skip_unstarted_reactivation(
    db: AsyncSession, campaign: Campaign, reason: str
) -> None:
    if not campaign.reactivation:
        return
    recipients = CampaignRecipient.__table__
    values = {"reactivation_cycle": None}
    if campaign.delivery_provider != DeliveryProvider.APPLE:
        values.update(google_status=RecipientStatus.SKIPPED, last_error=reason)
    if campaign.delivery_provider != DeliveryProvider.GOOGLE:
        values.update(apple_status=RecipientStatus.SKIPPED, apple_skip_reason=reason)
    await db.execute(
        recipients.update()
        .where(
            recipients.c.campaign_id == campaign.id,
            recipients.c.merchant_id == campaign.merchant_id,
        )
        .values(**values)
    )


async def cancel(db: AsyncSession, campaign: Campaign, actor_id: UUID) -> CampaignView:
    if campaign.status == CampaignStatus.CANCELLED:
        return CampaignView.model_validate(campaign)
    if campaign.status not in {CampaignStatus.DRAFT, CampaignStatus.SCHEDULED}:
        raise CampaignRule(
            "CAMPAIGN_IMMUTABLE", "Only a draft or scheduled campaign can be cancelled."
        )
    fields = {
        "status": CampaignStatus.CANCELLED,
        "completed_at": await db.scalar(select(func.clock_timestamp())),
    }
    await update(db, campaign, fields, allowed_fields=fields.keys())
    await skip_unstarted_reactivation(db, campaign, "CAMPAIGN_CANCELLED")
    audit(db, campaign, actor_id, "campaign_cancelled")
    return CampaignView.model_validate(campaign)


def audience(
    tenant: UUID,
    data: AudienceInput,
    instant: datetime,
    *,
    campaign_id: UUID | None = None,
):
    query = select(Customer.id).where(
        Customer.merchant_id == tenant, Customer.is_active
    )
    if data.target_type == TargetType.BY_BRANCH:
        query = query.where(Customer.registration_branch_id == data.target_branch_id)
    if data.target_type == TargetType.SELECTED_CUSTOMERS:
        if campaign_id is not None:
            query = query.where(
                exists().where(
                    CampaignRecipient.merchant_id == tenant,
                    CampaignRecipient.campaign_id == campaign_id,
                    CampaignRecipient.customer_id == Customer.id,
                )
            )
        else:
            query = query.where(Customer.id.in_(data.selected_customer_ids))
    if (
        data.audience_filters is not None
        and (predicate := criteria(tenant, data.audience_filters, instant)) is not None
    ):
        query = query.where(predicate)
    return query


def _campaign_audience(campaign: Campaign, instant: datetime):
    # Existing selected-customer IDs live in the recipient table and stay server-side.
    data = AudienceInput.model_construct(
        target_type=campaign.target_type,
        target_branch_id=campaign.target_branch_id,
        audience_filters=AudienceFilters.model_validate(campaign.audience_filters)
        if campaign.audience_filters
        else None,
    )
    return audience(campaign.merchant_id, data, instant, campaign_id=campaign.id)


async def preview(
    db: AsyncSession, campaign: Campaign, merchant: Merchant
) -> AudiencePreview:
    instant = campaign.scheduled_at or datetime.now(timezone.utc)
    return await preview_counts(db, merchant, _campaign_audience(campaign, instant))


async def preview_filters(
    db: AsyncSession, data: AudienceInput, merchant: Merchant
) -> AudiencePreview:
    await validate_target(db, merchant.id, data)
    return await preview_counts(
        db, merchant, audience(merchant.id, data, datetime.now(timezone.utc))
    )


async def preview_counts(
    db: AsyncSession, merchant: Merchant, query
) -> AudiencePreview:
    selected = query.add_columns(Customer.registration_branch_id).subquery()
    subscribed = (
        select(Branch.id)
        .where(
            Branch.id == selected.c.registration_branch_id,
            Branch.merchant_id == merchant.id,
            Branch.is_active,
            covered(merchant.id, Branch.id),
        )
        .exists()
    )
    apple = apple_registered(literal(merchant.id), selected.c.id)
    google = exists().where(
        GoogleObject.merchant_id == merchant.id,
        GoogleObject.customer_id == selected.c.id,
        GoogleObject.has_users,
        GoogleObject.synced_tag.is_not(None),
        GoogleClass.id == GoogleObject.class_ref,
        GoogleClass.review_status == "APPROVED",
    )
    consented = google_authorized(literal(merchant.id), selected.c.id)
    total, registered, saved, authorized, apple_authorized = (
        await db.execute(
            select(
                func.count(),
                func.count().filter(apple),
                func.count().filter(google),
                func.count().filter(
                    google,
                    subscribed,
                    consented,
                ),
                func.count().filter(apple, subscribed, consented),
            ).select_from(selected)
        )
    ).one()
    return AudiencePreview(
        targeted_customers=total if merchant.is_active else 0,
        apple_registered_customers=registered if merchant.is_active else 0,
        google_reported_saved_customers=saved if merchant.is_active else 0,
        google_marketing_eligible_customers=authorized
        if merchant.is_active
        and merchant.marketing_enabled
        and google_blocker() is None
        else 0,
        google_delivery_blocker=google_blocker()
        if merchant.marketing_enabled
        else "MARKETING_DISABLED",
        apple_marketing_eligible_customers=apple_authorized
        if merchant.is_active and merchant.marketing_enabled and apple_blocker() is None
        else 0,
        apple_delivery_blocker=apple_blocker()
        if merchant.marketing_enabled
        else "MARKETING_DISABLED",
    )


async def materialize(db: AsyncSession, campaign: Campaign, instant: datetime) -> None:
    selected = _campaign_audience(campaign, instant)
    recipient = CampaignRecipient.__table__
    state_type = recipient.c.google_status.type
    pending = literal(RecipientStatus.PENDING, type_=state_type)
    skipped = literal(RecipientStatus.SKIPPED, type_=state_type)
    authorized = google_authorized(literal(campaign.merchant_id), Customer.id)
    google = campaign.delivery_provider != DeliveryProvider.APPLE
    apple = campaign.delivery_provider != DeliveryProvider.GOOGLE

    def states(eligible):
        fields = {}
        if google:
            fields.update(
                google_status=case((eligible, pending), else_=skipped),
                next_attempt_at=case(
                    (eligible, literal(instant, type_=recipient.c.next_attempt_at.type))
                ),
                last_error=case((~eligible, "MARKETING_AUTHORIZATION_REQUIRED")),
            )
        if apple:
            fields.update(
                apple_status=case((eligible, pending), else_=skipped),
                apple_skip_reason=case((~eligible, "MARKETING_AUTHORIZATION_REQUIRED")),
            )
        return fields

    if campaign.target_type == TargetType.SELECTED_CUSTOMERS:
        # The worker checks current consent and activity for all reactivation recipients,
        # including those who became inactive or returned since selection.
        eligible = (
            literal(True)
            if campaign.reactivation
            else CampaignRecipient.customer_id.in_(selected.where(authorized))
        )
        await db.execute(
            recipient.update()
            .where(
                CampaignRecipient.merchant_id == campaign.merchant_id,
                CampaignRecipient.campaign_id == campaign.id,
                literal(True)
                if campaign.reactivation
                else CampaignRecipient.customer_id.in_(selected),
            )
            .values(
                **states(eligible),
                notification_language=_notification_language(
                    campaign.merchant_id, CampaignRecipient.customer_id
                ),
            )
        )
        return
    fields = {
        **states(authorized),
        "notification_language": _notification_language(
            campaign.merchant_id, Customer.id
        ),
    }
    targets = selected.with_only_columns(
        literal(campaign.id),
        literal(campaign.merchant_id),
        Customer.id,
        *fields.values(),
    )
    await db.execute(
        insert(CampaignRecipient)
        .from_select(
            [
                "campaign_id",
                "merchant_id",
                "customer_id",
                *fields,
            ],
            targets,
        )
        .on_conflict_do_nothing()
    )


async def with_counts(
    db: AsyncSession, views: list[CampaignView], tenant: UUID
) -> list[CampaignView]:
    if not views:
        return views
    google = CampaignRecipient.google_status
    apple = CampaignRecipient.apple_status
    states = (RecipientStatus.ACCEPTED, RecipientStatus.FAILED, RecipientStatus.SKIPPED)
    rows = (
        await db.execute(
            select(
                CampaignRecipient.campaign_id,
                func.count(),
                *(
                    func.count().filter(channel == status)
                    for channel in (google, apple)
                    for status in states
                ),
                *(
                    func.count().filter(
                        channel.in_(
                            (RecipientStatus.PENDING, RecipientStatus.PROCESSING)
                        )
                    )
                    for channel in (google, apple)
                ),
            )
            .where(
                CampaignRecipient.merchant_id == tenant,
                CampaignRecipient.campaign_id.in_([view.id for view in views]),
                or_(google.is_not(None), apple.is_not(None)),
            )
            .group_by(CampaignRecipient.campaign_id)
        )
    ).all()
    counts = {row[0]: row[1:] for row in rows}
    branch_ids = {
        view.id: view.audience_filters.branch_ids
        if view.audience_filters and view.audience_filters.branch_ids
        else [view.target_branch_id]
        if view.target_branch_id is not None
        else []
        for view in views
    }
    selected = {branch for ids in branch_ids.values() for branch in ids}
    names = {}
    if selected:
        labels = await db.execute(
            select(Branch.id, Branch.name, Branch.name_ar, Branch.name_en).where(
                Branch.merchant_id == tenant,
                Branch.id.in_(selected),
            )
        )
        names = {
            row["id"]: WorkspaceDisplayName.model_validate(row)
            for row in labels.mappings()
        }
    for view in views:
        view.target_branches = {
            id_: names[id_] for id_ in branch_ids[view.id] if id_ in names
        }
        (
            total,
            accepted,
            failed,
            skipped,
            apple_accepted,
            apple_failed,
            apple_skipped,
            pending_google,
            pending_apple,
        ) = counts.get(view.id, (0,) * 9)
        view.targeted_customers = total
        view.apple = WalletOperationCounts(
            accepted=apple_accepted,
            failed=apple_failed,
            skipped=apple_skipped,
            pending=pending_apple,
        )
        view.google = WalletOperationCounts(
            accepted=accepted,
            failed=failed,
            skipped=skipped,
            pending=pending_google,
        )
    return views


async def detail(db: AsyncSession, campaign: Campaign) -> CampaignDetail:
    [base] = await with_counts(
        db, [CampaignView.model_validate(campaign)], campaign.merchant_id
    )
    recipients = []
    if campaign.target_type == TargetType.SELECTED_CUSTOMERS:
        recipients = list(
            await db.scalars(
                select(CampaignRecipient.customer_id)
                .where(
                    CampaignRecipient.campaign_id == campaign.id,
                    CampaignRecipient.merchant_id == campaign.merchant_id,
                )
                .order_by(CampaignRecipient.customer_id)
            )
        )
    return CampaignDetail(**base.model_dump(), selected_customer_ids=recipients)


def campaign_in_branch(branch_id: UUID):
    branches = Campaign.audience_filters["branch_ids"]
    selected = (
        select(CampaignRecipient.customer_id)
        .join(
            Customer,
            (Customer.id == CampaignRecipient.customer_id)
            & (Customer.merchant_id == CampaignRecipient.merchant_id),
        )
        .where(
            CampaignRecipient.campaign_id == Campaign.id,
            CampaignRecipient.merchant_id == Campaign.merchant_id,
            Customer.registration_branch_id == branch_id,
        )
        .exists()
    )
    return or_(
        Campaign.target_branch_id == branch_id,
        (Campaign.target_type == TargetType.SELECTED_CUSTOMERS) & selected,
        (Campaign.target_type == TargetType.ALL_CUSTOMERS)
        & or_(branches.is_(None), branches == [], branches.contains([str(branch_id)])),
    )


async def history(
    db: AsyncSession, tenant: UUID, filters: CampaignFilters
) -> PaginatedResponse[CampaignView]:
    column = (
        translated_sort(Campaign, "title", filters.sort_language)
        if filters.sort_by == "title"
        else getattr(Campaign, filters.sort_by)
    )
    ascending = filters.sort_direction == "asc"
    order = column.asc() if ascending else column.desc()
    tie = Campaign.id.asc() if ascending else Campaign.id.desc()
    query = (
        select(Campaign)
        .where(
            Campaign.merchant_id == tenant,
            *filters.date_predicates(Campaign.created_at),
        )
        .order_by(order.nulls_last(), tie)
    )
    if filters.status is not None:
        query = query.where(Campaign.status == filters.status)
    if filters.branch_id is not None:
        query = query.where(campaign_in_branch(filters.branch_id))
    if filters.search:
        query = query.where(
            or_(
                translated_search(Campaign, filters.search, "title", "message"),
                Campaign.name.icontains(filters.search, autoescape=True),
            )
        )
    page = await paginate(
        db, query, CampaignView, page=filters.page, page_size=filters.page_size
    )
    await with_counts(db, page.items, tenant)
    return page

from uuid import UUID

from sqlalchemy import func, or_, select, union, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.features.analytics.period import Period
from app.features.analytics.metrics import CHART_SIZE, bucket, series
from app.features.analytics.schema import (
    ChartPoint,
    MarketingFilters,
    MarketingGroup,
    MarketingOverview,
    ProviderResults,
    WalletOverview,
)
from app.features.branches.model import Branch
from app.features.customers.model import Customer
from app.features.marketing.service import campaign_in_branch
from app.features.marketing.model import (
    Campaign,
    CampaignRecipient,
    CampaignStatus,
    RecipientStatus,
)
from app.features.wallet.model import (
    GoogleObject,
    JobStatus,
    WalletJob,
    WalletPass,
    WalletRegistration,
)


async def wallet(db: AsyncSession, merchant_id: UUID | None) -> WalletOverview:
    apple = select(WalletPass.id, WalletPass.merchant_id, WalletPass.customer_id)
    google = select(
        GoogleObject.merchant_id,
        GoogleObject.customer_id,
        GoogleObject.synced_tag,
        GoogleObject.issued_at,
        GoogleObject.has_users,
    )
    jobs = select(WalletJob.status, WalletJob.next_attempt_at, WalletJob.updated_at)
    if merchant_id is not None:
        apple = apple.where(WalletPass.merchant_id == merchant_id)
        google = google.where(GoogleObject.merchant_id == merchant_id)
        jobs = jobs.where(WalletJob.merchant_id == merchant_id)
    passes, devices = (
        await db.execute(
            apple.with_only_columns(
                func.count(),
                func.count().filter(
                    select(WalletRegistration.pass_id)
                    .where(WalletRegistration.pass_id == WalletPass.id)
                    .exists(),
                ),
                maintain_column_froms=True,
            )
        )
    ).one()
    objects, provisioned, generated, saved = (
        await db.execute(
            google.with_only_columns(
                func.count(),
                func.count(GoogleObject.synced_tag),
                func.count(GoogleObject.issued_at),
                func.count().filter(GoogleObject.has_users.is_(True)),
                maintain_column_froms=True,
            )
        )
    ).one()
    identities = union(
        apple.with_only_columns(WalletPass.merchant_id, WalletPass.customer_id),
        google.with_only_columns(GoogleObject.merchant_id, GoogleObject.customer_id),
    ).subquery()
    distinct_customers = await db.scalar(select(func.count()).select_from(identities))
    pending, processing, overdue, failed, completed = (
        await db.execute(
            jobs.with_only_columns(
                func.count().filter(WalletJob.status == JobStatus.PENDING),
                func.count().filter(WalletJob.status == JobStatus.PROCESSING),
                func.count().filter(
                    WalletJob.status == JobStatus.PENDING,
                    WalletJob.next_attempt_at < func.statement_timestamp(),
                ),
                func.count().filter(WalletJob.status == JobStatus.FAILED),
                func.max(WalletJob.updated_at).filter(
                    WalletJob.status == JobStatus.COMPLETED
                ),
                maintain_column_froms=True,
            )
        )
    ).one()
    return WalletOverview(
        merchant_id=merchant_id,
        apple_enabled=settings.APPLE_WALLET_ENABLED,
        google_enabled=settings.GOOGLE_WALLET_ENABLED,
        apple_push_enabled=settings.APPLE_APNS_ENABLED,
        apple_passes=passes,
        apple_passes_with_device_registration=devices,
        google_objects=objects,
        google_provisioned=provisioned,
        google_prepared_only=objects - provisioned,
        google_save_links_generated=generated,
        google_reported_saved=saved,
        distinct_customers=distinct_customers,
        pending=pending,
        processing=processing,
        overdue_pending=overdue,
        failed=failed,
        last_completed_at=completed,
    )


async def marketing(
    db: AsyncSession, merchant_id: UUID, period: Period, filters: MarketingFilters
) -> MarketingOverview:
    campaigns = select(Campaign.id, Campaign.status).where(
        Campaign.merchant_id == merchant_id,
        *period.current.contains(Campaign.created_at),
    )
    if filters.status is not None:
        campaigns = campaigns.where(Campaign.status == filters.status)
    if filters.branch_id is not None:
        campaigns = campaigns.where(campaign_in_branch(filters.branch_id))
    group = campaigns.subquery()
    statuses = dict.fromkeys(CampaignStatus, 0)
    statuses.update(
        (
            await db.execute(
                select(group.c.status, func.count()).group_by(group.c.status)
            )
        ).all()
    )
    r = CampaignRecipient
    recipients = (
        select(
            r.campaign_id,
            r.customer_id,
            r.google_status,
            r.apple_status,
            r.accepted_at,
            r.apple_accepted_at,
            r.updated_at,
            Customer.registration_branch_id.label("branch_id"),
        )
        .join(
            Customer,
            (Customer.id == r.customer_id) & (Customer.merchant_id == r.merchant_id),
        )
        .where(
            r.merchant_id == merchant_id,
            r.campaign_id.in_(select(group.c.id)),
            or_(r.google_status.is_not(None), r.apple_status.is_not(None)),
        )
    )
    if filters.branch_id is not None:
        recipients = recipients.where(
            Customer.registration_branch_id == filters.branch_id
        )
    rows = recipients.subquery().c

    def counts(channel):
        return (
            func.count().filter(channel == RecipientStatus.ACCEPTED),
            func.count().filter(channel == RecipientStatus.FAILED),
            func.count().filter(channel == RecipientStatus.SKIPPED),
            func.count().filter(
                channel.in_((RecipientStatus.PENDING, RecipientStatus.PROCESSING))
            ),
        )

    google, apple = counts(rows.google_status), counts(rows.apple_status)
    (
        total,
        customers,
        accepted,
        failed,
        skipped,
        pending,
        apple_accepted,
        apple_failed,
        apple_skipped,
        apple_pending,
    ) = (
        await db.execute(
            select(
                func.count(),
                func.count(func.distinct(rows.customer_id)),
                *google,
                *apple,
            )
        )
    ).one()
    result = MarketingOverview(
        period=period,
        merchant_id=merchant_id,
        total_campaigns=sum(statuses.values()),
        statuses=statuses,
        targeted_recipients=total,
        distinct_targeted_customers=customers,
        apple=ProviderResults(
            accepted=apple_accepted,
            failed=apple_failed,
            skipped=apple_skipped,
            pending=apple_pending,
        ),
        google=ProviderResults(
            accepted=accepted,
            failed=failed,
            skipped=skipped,
            pending=pending,
        ),
    )
    if filters.include_breakdown:
        for state, google_time, apple_time in (
            (RecipientStatus.ACCEPTED, rows.accepted_at, rows.apple_accepted_at),
            (RecipientStatus.FAILED, rows.updated_at, rows.updated_at),
        ):
            times = union_all(
                select(google_time.label("stamp")).where(
                    rows.google_status == state, *period.current.contains(google_time)
                ),
                select(apple_time.label("stamp")).where(
                    rows.apple_status == state, *period.current.contains(apple_time)
                ),
            ).subquery()
            stamp = times.c.stamp
            interval = bucket(stamp, period)
            timeline = await db.execute(
                select(interval, func.count())
                .group_by(interval)
                .order_by(interval.desc())
                .limit(CHART_SIZE + 1)
            )
            result.activity.append(
                series(
                    period,
                    f"marketing_{state.value.lower()}",
                    [
                        ChartPoint(bucket=point, value=value)
                        for point, value in timeline
                    ],
                )
            )
        for model, key, name, name_ar, name_en, output in (
            (
                Campaign,
                rows.campaign_id,
                func.coalesce(Campaign.name, Campaign.title),
                Campaign.title_ar,
                Campaign.title_en,
                result.campaigns,
            ),
            (
                Branch,
                rows.branch_id,
                Branch.name,
                Branch.name_ar,
                Branch.name_en,
                result.branches,
            ),
        ):
            ranking = await db.execute(
                select(
                    model.id,
                    name.label("name"),
                    name_ar.label("name_ar"),
                    name_en.label("name_en"),
                    func.count().label("recipients"),
                    (google[0] + apple[0]).label("accepted"),
                    (google[1] + apple[1]).label("failed"),
                )
                .join(rows.campaign_id.table, key == model.id)
                .where(model.merchant_id == merchant_id)
                .group_by(model.id)
                .order_by(func.count().desc(), model.id)
                .limit(5)
            )
            output.extend(
                MarketingGroup.model_validate(row) for row in ranking.mappings()
            )
    return result

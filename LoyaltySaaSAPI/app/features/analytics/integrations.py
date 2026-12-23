from uuid import UUID

from sqlalchemy import func, select, union
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.features.analytics.period import Period
from app.features.analytics.schema import MarketingFilters, MarketingOverview, ProviderResults, WalletOverview
from app.features.marketing.model import Campaign, CampaignRecipient, CampaignStatus, RecipientStatus
from app.features.wallet.model import GoogleObject, JobStatus, WalletJob, WalletPass, WalletRegistration


async def wallet(db: AsyncSession, merchant_id: UUID | None) -> WalletOverview:
    apple = select(WalletPass.id, WalletPass.merchant_id, WalletPass.customer_id)
    google = select(GoogleObject.merchant_id, GoogleObject.customer_id, GoogleObject.synced_tag, GoogleObject.issued_at,
                    GoogleObject.has_users)
    jobs = select(WalletJob.status, WalletJob.next_attempt_at, WalletJob.updated_at)
    if merchant_id is not None:
        apple = apple.where(WalletPass.merchant_id == merchant_id)
        google = google.where(GoogleObject.merchant_id == merchant_id)
        jobs = jobs.where(WalletJob.merchant_id == merchant_id)
    passes, devices = (await db.execute(apple.with_only_columns(func.count(), func.count().filter(
        select(WalletRegistration.pass_id).where(WalletRegistration.pass_id == WalletPass.id).exists(),
    ), maintain_column_froms=True))).one()
    objects, provisioned, generated, saved = (await db.execute(google.with_only_columns(
        func.count(), func.count(GoogleObject.synced_tag), func.count(GoogleObject.issued_at),
        func.count().filter(GoogleObject.has_users.is_(True)), maintain_column_froms=True,
    ))).one()
    identities = union(apple.with_only_columns(WalletPass.merchant_id, WalletPass.customer_id),
                       google.with_only_columns(GoogleObject.merchant_id, GoogleObject.customer_id)).subquery()
    distinct_customers = await db.scalar(select(func.count()).select_from(identities))
    pending, processing, overdue, failed, completed = (await db.execute(jobs.with_only_columns(
        func.count().filter(WalletJob.status == JobStatus.PENDING), func.count().filter(WalletJob.status == JobStatus.PROCESSING),
        func.count().filter(WalletJob.status == JobStatus.PENDING, WalletJob.next_attempt_at < func.statement_timestamp()),
        func.count().filter(WalletJob.status == JobStatus.FAILED),
        func.max(WalletJob.updated_at).filter(WalletJob.status == JobStatus.COMPLETED), maintain_column_froms=True,
    ))).one()
    return WalletOverview(merchant_id=merchant_id, apple_enabled=settings.APPLE_WALLET_ENABLED, google_enabled=settings.GOOGLE_WALLET_ENABLED,
        apple_push_enabled=settings.APPLE_APNS_ENABLED, apple_passes=passes, apple_passes_with_device_registration=devices,
        google_objects=objects, google_provisioned=provisioned, google_prepared_only=objects - provisioned, google_save_links_generated=generated,
        google_reported_saved=saved, distinct_customers=distinct_customers, pending=pending, processing=processing, overdue_pending=overdue,
        failed=failed, last_completed_at=completed)


async def marketing(db: AsyncSession, merchant_id: UUID, period: Period, filters: MarketingFilters) -> MarketingOverview:
    campaigns = select(Campaign.id, Campaign.status).where(Campaign.merchant_id == merchant_id, *period.current.contains(Campaign.created_at))
    if filters.status is not None:
        campaigns = campaigns.where(Campaign.status == filters.status)
    group = campaigns.subquery()
    statuses = dict.fromkeys(CampaignStatus, 0)
    statuses.update((await db.execute(select(group.c.status, func.count()).group_by(group.c.status))).all())
    r = CampaignRecipient
    total, customers, accepted, failed, skipped = (await db.execute(select(
        func.count(), func.count(func.distinct(r.customer_id)), func.count().filter(r.google_status == RecipientStatus.ACCEPTED),
        func.count().filter(r.google_status == RecipientStatus.FAILED), func.count().filter(r.google_status == RecipientStatus.SKIPPED),
    ).where(r.merchant_id == merchant_id, r.campaign_id.in_(select(group.c.id)), r.google_status.is_not(None)))).one()
    return MarketingOverview(period=period, merchant_id=merchant_id, total_campaigns=sum(statuses.values()), statuses=statuses,
        targeted_recipients=total, distinct_targeted_customers=customers, apple=ProviderResults(skipped=total),
        google=ProviderResults(accepted=accepted, failed=failed, skipped=skipped, pending=total - accepted - failed - skipped))

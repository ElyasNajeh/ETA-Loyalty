from datetime import datetime
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import distinct, func, or_, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.business_time import BUSINESS_ZONE
from app.features.branches.model import Branch
from app.features.branches.schema import DEFAULT_PROXIMITY_RADIUS
from app.features.subscriptions.access import covered
from app.features.subscriptions.model import Subscription
from app.features.wallet.model import GoogleClass, JobStatus, WalletJob, WalletPass

LOCATION_LIMIT = 10
_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def open_at(hours: dict | None, instant: datetime) -> bool | None:
    if hours is None:
        return None
    local = instant.astimezone(BUSINESS_ZONE)
    day = local.weekday()
    now = local.strftime("%H:%M")
    for interval in hours.get(_WEEKDAYS[day], ()):
        opens, closes = interval["opens"], interval["closes"]
        if opens <= now and (now < closes or opens > closes):
            return True
    for interval in hours.get(_WEEKDAYS[day - 1], ()):
        opens, closes = interval["opens"], interval["closes"]
        if opens > closes and now < closes:
            return True
    return False


def _eligible(merchant_id):
    return (
        Branch.merchant_id == merchant_id,
        Branch.is_active,
        Branch.proximity_enabled,
        covered(Branch.merchant_id, Branch.id),
    )


def _ranked(merchant_id, provider_flag, *columns):
    return (
        select(*columns)
        .where(*_eligible(merchant_id), provider_flag)
        .order_by(Branch.created_at, Branch.id)
        .limit(LOCATION_LIMIT)
    )


def pass_locations(merchant_id, *, google: bool = False):
    """Correlated scalar expression so revisions and locations use one MVCC snapshot."""
    selected = _ranked(
        merchant_id,
        Branch.google_proximity_enabled if google else Branch.apple_proximity_enabled,
        Branch.id,
        Branch.created_at,
        Branch.latitude,
        Branch.longitude,
        Branch.proximity_radius,
        Branch.proximity_message,
        Branch.proximity_message_ar,
        Branch.proximity_message_en,
    )
    selected = selected.correlate(merchant_id.class_).subquery()
    item = func.jsonb_build_object(
        "latitude",
        selected.c.latitude,
        "longitude",
        selected.c.longitude,
        "radius",
        selected.c.proximity_radius,
        "message",
        selected.c.proximity_message,
        "message_ar",
        selected.c.proximity_message_ar,
        "message_en",
        selected.c.proximity_message_en,
    )
    return select(
        func.jsonb_agg(aggregate_order_by(item, selected.c.created_at, selected.c.id))
    ).scalar_subquery()


def apple_relevance(locations: list[dict] | None, merchant_name: str) -> dict:
    if not locations:
        return {}
    return {
        "maxDistance": min(
            item["radius"] or DEFAULT_PROXIMITY_RADIUS for item in locations
        ),
        "locations": [
            {
                "latitude": item["latitude"],
                "longitude": item["longitude"],
                "relevantText": item.get("message_en")
                or item["message"]
                or f"{merchant_name} is nearby.",
                **(
                    {"message_ar": item["message_ar"]} if item.get("message_ar") else {}
                ),
            }
            for item in locations
        ],
    }


def google_locations(locations: list[dict] | None) -> list[dict]:
    return [
        {"latitude": item["latitude"], "longitude": item["longitude"]}
        for item in locations or ()
    ]


class LocationCoverage(BaseModel):
    branch_id: UUID
    name: str
    name_ar: str | None
    name_en: str | None
    requested_radius_meters: int
    open_now: bool | None


class ProviderCoverage(BaseModel):
    enabled: bool
    selected_locations: int
    maximum_locations: int = LOCATION_LIMIT
    radius: str
    custom_message: bool
    working_hours_supported: bool = False
    resources: int
    pending_resources: int
    failed_resources: int
    synchronized_locations: int | None


class ProximityStatus(BaseModel):
    business_timezone: str = BUSINESS_ZONE.key
    configured_branches: int
    eligible_branches: int
    omitted_branches: int
    selected_branches: list[LocationCoverage]
    apple: ProviderCoverage
    google: ProviderCoverage


async def coverage(
    db: AsyncSession, merchant_id: UUID, active: bool, instant: datetime
) -> ProximityStatus:
    configured, eligible, apple_locations, google_location_count = (
        await db.execute(
            select(
                func.count().filter(Branch.proximity_enabled),
                func.count().filter(*_eligible(merchant_id)),
                func.count().filter(
                    *_eligible(merchant_id), Branch.apple_proximity_enabled
                ),
                func.count().filter(
                    *_eligible(merchant_id), Branch.google_proximity_enabled
                ),
            ).where(Branch.merchant_id == merchant_id)
        )
    ).one()
    eligible = eligible if active else 0
    apple_locations = min(apple_locations, LOCATION_LIMIT) if active else 0
    google_location_count = min(google_location_count, LOCATION_LIMIT) if active else 0
    branches = (
        list(
            await db.scalars(
                select(Branch)
                .where(
                    or_(
                        Branch.id.in_(
                            _ranked(
                                merchant_id, Branch.apple_proximity_enabled, Branch.id
                            )
                        ),
                        Branch.id.in_(
                            _ranked(
                                merchant_id, Branch.google_proximity_enabled, Branch.id
                            )
                        ),
                    )
                )
                .order_by(Branch.created_at, Branch.id)
            )
        )
        if eligible
        else []
    )
    total, pending, failed = (
        await db.execute(
            select(
                func.count(distinct(WalletPass.id)),
                func.count(distinct(WalletPass.id)).filter(
                    WalletJob.status.in_((JobStatus.PENDING, JobStatus.PROCESSING))
                ),
                func.count(distinct(WalletPass.id)).filter(
                    WalletJob.status == JobStatus.FAILED
                ),
            )
            .outerjoin(
                WalletJob,
                (WalletJob.pass_id == WalletPass.id)
                & (WalletJob.merchant_id == WalletPass.merchant_id)
                & (
                    (WalletJob.status.in_((JobStatus.PENDING, JobStatus.PROCESSING)))
                    | (
                        (WalletJob.status == JobStatus.FAILED)
                        & (WalletJob.claimed_tag == WalletPass.update_tag)
                    )
                ),
            )
            .where(WalletPass.merchant_id == merchant_id)
        )
    ).one()
    program = (
        await db.execute(
            select(
                GoogleClass.review_status,
                GoogleClass.update_tag,
                GoogleClass.synced_tag,
                (
                    select(WalletJob.status)
                    .where(WalletJob.google_class_id == GoogleClass.id)
                    .order_by(WalletJob.created_at.desc(), WalletJob.id.desc())
                    .limit(1)
                    .scalar_subquery()
                ).label("job"),
                select(Subscription.id)
                .where(
                    Subscription.merchant_id == merchant_id,
                    Subscription.expiration_processed_at.is_(None),
                    Subscription.expires_at <= func.statement_timestamp(),
                )
                .exists()
                .label("expiration_due"),
            ).where(
                GoogleClass.merchant_id == merchant_id, GoogleClass.branch_id.is_(None)
            )
        )
    ).one_or_none()
    google_current = bool(
        program
        and program.review_status == "APPROVED"
        and program.update_tag == program.synced_tag
        and not program.expiration_due
    )
    google_failed = bool(
        program and program.job == JobStatus.FAILED and not google_current
    )
    apple_enabled = settings.APPLE_WALLET_ENABLED
    google_enabled = settings.GOOGLE_WALLET_ENABLED
    return ProximityStatus(
        configured_branches=configured,
        eligible_branches=eligible,
        omitted_branches=eligible - len(branches),
        selected_branches=[
            LocationCoverage(
                branch_id=b.id,
                name=b.name,
                name_ar=b.name_ar,
                name_en=b.name_en,
                requested_radius_meters=b.proximity_radius or DEFAULT_PROXIMITY_RADIUS,
                open_now=open_at(b.working_hours, instant),
            )
            for b in branches
        ],
        apple=ProviderCoverage(
            enabled=apple_enabled,
            selected_locations=apple_locations,
            radius="pass_maximum",
            custom_message=True,
            resources=total,
            pending_resources=pending,
            failed_resources=failed,
            # APNs accepts refresh signals but does not attest to the device payload.
            synchronized_locations=None,
        ),
        google=ProviderCoverage(
            enabled=google_enabled,
            selected_locations=google_location_count,
            radius="google_controlled",
            custom_message=False,
            resources=int(program is not None),
            pending_resources=int(
                bool(program and not google_current and not google_failed)
            ),
            failed_resources=int(google_failed),
            synchronized_locations=google_location_count if google_current else None,
        ),
    )

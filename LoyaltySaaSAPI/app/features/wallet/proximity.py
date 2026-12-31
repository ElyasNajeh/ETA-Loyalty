from datetime import datetime
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import Numeric, case, cast, distinct, func, select, true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.business_time import BUSINESS_ZONE
from app.features.branches.model import Branch
from app.features.branches.schema import DEFAULT_PROXIMITY_RADIUS
from app.features.subscriptions.access import covered
from app.features.subscriptions.model import Subscription
from app.features.wallet.model import (
    GoogleClass,
    JobStatus,
    WalletJob,
    WalletPass,
    WalletRegistration,
)
from app.features.wallet.schema import ApplePassUpdateState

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


def pass_locations(
    merchant_id,
    *,
    google: bool = False,
    preferred=None,
    overflow_for=None,
    customer_enabled=None,
):
    """One correlated card snapshot. Rank primaries first, then one approach per branch per round."""
    provider = (
        Branch.google_proximity_enabled if google else Branch.apple_proximity_enabled
    )
    primary = func.jsonb_build_array(
        func.jsonb_build_object(
            "latitude", Branch.latitude, "longitude", Branch.longitude
        )
    )
    points = (
        func.jsonb_array_elements(primary.op("||")(Branch.approach_locations))
        .table_valued("value", with_ordinality="position")
        .render_derived()
    )
    point = cast(points.c.value, JSONB)
    lat = cast(point["latitude"].astext, Numeric)
    lng = cast(point["longitude"].astext, Numeric)
    home = case((Branch.id == preferred, 0), else_=1)
    ordering = (points.c.position, home, Branch.created_at, Branch.id)
    item = func.jsonb_build_object(
        "branch",
        Branch.id,
        "latitude",
        lat,
        "longitude",
        lng,
        "radius",
        Branch.proximity_radius,
        "message",
        Branch.proximity_message,
        "message_ar",
        Branch.proximity_message_ar,
        "message_en",
        Branch.proximity_message_en,
    )
    candidates = (
        select(
            Branch.id,
            points.c.position,
            home.label("priority"),
            Branch.created_at,
            item.label("item"),
            func.row_number()
            .over(
                partition_by=(func.round(lat, 6), func.round(lng, 6)), order_by=ordering
            )
            .label("duplicate"),
        )
        .select_from(Branch)
        .join(points, true())
        .where(*_eligible(merchant_id), provider)
        .correlate_except(Branch, points)
        .subquery()
    )
    c = candidates.c
    order = (c.position, c.priority, c.created_at, c.id)
    ranked = (
        select(
            c.id,
            c.position,
            c.item,
            func.row_number().over(order_by=order).label("slot"),
        )
        .where(c.duplicate == 1)
        .subquery()
    )
    r = ranked.c
    selected = select(r.item, r.slot)
    if overflow_for is not None:
        # A shared Google class already owns the first ten. The object may supply
        # ten different locations, prioritizing its customer's registration branch.
        priority = case((r.id == overflow_for, 0), else_=1)
        selected = (
            selected.add_columns(priority.label("home"), r.position)
            .where(r.slot > LOCATION_LIMIT)
            .order_by(r.position, priority, r.slot)
        )
    else:
        selected = selected.order_by(r.slot)
    locations = selected.correlate_except(ranked).limit(LOCATION_LIMIT).subquery().c
    sort = (
        (locations.position, locations.home, locations.slot)
        if overflow_for is not None
        else (locations.slot,)
    )
    result = select(
        func.jsonb_agg(aggregate_order_by(locations.item, *sort))
    ).scalar_subquery()
    if customer_enabled is not None:
        return case((customer_enabled, result))
    return result


async def apple_pass_update_state(
    db: AsyncSession, merchant_id: UUID, customer_id: UUID
) -> ApplePassUpdateState:
    latest_job = (
        select(WalletJob.status)
        .where(WalletJob.merchant_id == merchant_id, WalletJob.pass_id == WalletPass.id)
        .order_by(
            WalletJob.status.in_((JobStatus.PENDING, JobStatus.PROCESSING)).desc(),
            WalletJob.created_at.desc(),
            WalletJob.id.desc(),
        )
        .limit(1)
        .scalar_subquery()
    )
    registered = (
        select(WalletRegistration.pass_id)
        .where(WalletRegistration.pass_id == WalletPass.id)
        .exists()
    )
    row = (
        await db.execute(
            select(latest_job).where(
                WalletPass.merchant_id == merchant_id,
                WalletPass.customer_id == customer_id,
                registered,
            )
        )
    ).one_or_none()
    if row is None:
        return "not_registered"
    if not (settings.APPLE_WALLET_ENABLED and settings.APPLE_APNS_ENABLED):
        return "unavailable"
    if row[0] in (JobStatus.PENDING, JobStatus.PROCESSING):
        return "queued"
    if row[0] == JobStatus.FAILED:
        return "failed"
    if row[0] == JobStatus.COMPLETED:
        return "processed"
    return "idle"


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
    eligible_locations: int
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
    configured, eligible, apple_requested, google_requested, apple, google = (
        await db.execute(
            select(
                func.count().filter(Branch.proximity_enabled),
                func.count().filter(*_eligible(merchant_id)),
                func.sum(1 + func.jsonb_array_length(Branch.approach_locations)).filter(
                    *_eligible(merchant_id), Branch.apple_proximity_enabled
                ),
                func.sum(1 + func.jsonb_array_length(Branch.approach_locations)).filter(
                    *_eligible(merchant_id), Branch.google_proximity_enabled
                ),
                pass_locations(merchant_id),
                pass_locations(merchant_id, google=True),
            ).where(Branch.merchant_id == merchant_id)
        )
    ).one()
    eligible = eligible if active else 0
    apple_locations = len(apple or []) if active else 0
    google_location_count = len(google or []) if active else 0
    selected = {UUID(row["branch"]) for row in (apple or []) + (google or [])}
    branches = (
        list(
            await db.scalars(
                select(Branch)
                .where(Branch.merchant_id == merchant_id, Branch.id.in_(selected))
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
    # Installed cards may still reference older default or branch classes.
    latest_job = (
        select(WalletJob.status)
        .where(WalletJob.google_class_id == GoogleClass.id)
        .order_by(WalletJob.created_at.desc(), WalletJob.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    expiration_due = (
        select(Subscription.id)
        .where(
            Subscription.merchant_id == merchant_id,
            Subscription.expiration_processed_at.is_(None),
            Subscription.expires_at <= func.statement_timestamp(),
        )
        .exists()
    )
    current = (
        (GoogleClass.review_status == "APPROVED")
        & (GoogleClass.update_tag == GoogleClass.synced_tag)
        & ~expiration_due
    ).is_(True)
    classes, synchronized, google_failed = (
        await db.execute(
            select(
                func.count(),
                func.count().filter(current),
                func.count().filter(~current, latest_job == JobStatus.FAILED),
            )
            .select_from(GoogleClass)
            .where(GoogleClass.merchant_id == merchant_id)
        )
    ).one()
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
            eligible_locations=(apple_requested or 0) if active else 0,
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
            eligible_locations=(google_requested or 0) if active else 0,
            selected_locations=google_location_count,
            radius="google_controlled",
            custom_message=False,
            resources=classes,
            pending_resources=classes - synchronized - google_failed,
            failed_resources=google_failed,
            synchronized_locations=google_location_count
            if classes and synchronized == classes
            else None,
        ),
    )

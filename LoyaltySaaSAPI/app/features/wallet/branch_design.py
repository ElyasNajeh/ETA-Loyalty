import logging
from typing import Literal
from uuid import UUID, uuid4

from anyio import CancelScope, to_thread
from fastapi import HTTPException, UploadFile
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import log_event
from app.features.audit.service import record
from app.features.auth.dependency import UserSession
from app.features.authorization.staff import lock_owner_merchant
from app.features.branches.service import branch_for_merchant
from app.features.merchants.model import Merchant
from app.features.loyalty.model import ProgramType, LoyaltySettings
from app.features.rewards.model import Reward
from app.features.subscriptions.access import require_coverage
from app.features.wallet.google_service import _enqueue
from app.features.wallet.identities import ensure_google_class
from app.features.wallet.model import (
    BRANCH_LOGOS,
    BRANCH_STRIPS,
    BRANCH_STAMPS,
    BranchCardDesign,
    CardDesign,
    GoogleClass,
)
from app.features.wallet.schema import (
    BranchDesignChanges,
    BranchDesignResponse,
    DesignResponse,
)
from app.features.wallet.service import STRIPS, _read_asset
from app.shared.bilingual import bilingual_values
from app.shared.images import normalize_upload, remove_image, write_image

_ASSETS = {
    "logo_path": BRANCH_LOGOS,
    "strip_image_path": BRANCH_STRIPS,
    "stamp_image_path": BRANCH_STAMPS,
}

_QUEUE_APPLE = text("""
WITH revision AS MATERIALIZED (SELECT wallet_next_update_tag() AS tag), affected AS (
    UPDATE apple_wallet_passes AS pass
       SET update_tag = revision.tag, updated_at = clock_timestamp(),
           http_revision_at = greatest(pass.http_revision_at + interval '1 second', date_trunc('second', clock_timestamp()))
      FROM customers, revision
     WHERE pass.merchant_id = :merchant AND customers.merchant_id = pass.merchant_id
       AND customers.id = pass.customer_id AND customers.registration_branch_id = :branch
    RETURNING pass.id, pass.merchant_id
)
INSERT INTO wallet_update_jobs (id, merchant_id, pass_id)
SELECT gen_random_uuid(), merchant_id, id FROM affected
ON CONFLICT (pass_id) WHERE status IN ('PENDING', 'PROCESSING')
DO UPDATE SET updated_at = clock_timestamp(),
              next_attempt_at = CASE WHEN wallet_update_jobs.status = 'PENDING'
                                     THEN clock_timestamp() ELSE wallet_update_jobs.next_attempt_at END
""")

_QUEUE_GOOGLE_OBJECTS = text("""
WITH changed AS (
    UPDATE google_wallet_objects AS object
       SET update_tag = object.update_tag + 1, updated_at = clock_timestamp()
      FROM customers
     WHERE object.merchant_id = :merchant AND customers.merchant_id = object.merchant_id
       AND customers.id = object.customer_id AND customers.registration_branch_id = :branch
    RETURNING object.id, object.merchant_id
)
INSERT INTO wallet_update_jobs (id, merchant_id, google_object_id)
SELECT gen_random_uuid(), merchant_id, id FROM changed
ON CONFLICT (google_object_id) WHERE status IN ('PENDING', 'PROCESSING') AND google_object_id IS NOT NULL
DO UPDATE SET updated_at = clock_timestamp()
""")


async def _snapshot(
    db: AsyncSession,
    actor: UserSession,
    merchant_id: UUID,
    branch_id: UUID,
    *,
    write: bool,
):
    merchant = await lock_owner_merchant(
        db, merchant_id, actor.claims, exclusive=write, operational=False
    )
    await branch_for_merchant(db, merchant_id, branch_id, active_only=write, lock=write)
    if write:
        await require_coverage(db, merchant_id, branch_id)
    design, custom = await effective_design(db, merchant_id, branch_id)
    return merchant, design, custom


async def effective_design(
    db: AsyncSession, merchant_id: UUID, branch_id: UUID
) -> tuple[CardDesign, BranchCardDesign | None]:
    return (
        await db.execute(
            select(CardDesign, BranchCardDesign)
            .outerjoin(
                BranchCardDesign,
                (BranchCardDesign.merchant_id == CardDesign.merchant_id)
                & (BranchCardDesign.branch_id == branch_id),
            )
            .where(CardDesign.merchant_id == merchant_id)
        )
    ).one()


def _response(
    merchant: Merchant,
    design: CardDesign,
    custom: BranchCardDesign | None,
    progress: tuple[ProgramType, int | None],
) -> BranchDesignResponse:
    base = DesignResponse.from_design(custom or design)
    return BranchDesignResponse(
        **base.model_dump(exclude={"has_strip_image"}),
        customized=custom is not None,
        has_logo=bool((custom.logo_path if custom else None) or merchant.logo),
        has_strip_image=bool(
            (custom.strip_image_path if custom else None) or design.strip_image_path
        ),
        has_custom_logo=bool(custom and custom.logo_path),
        has_custom_strip=bool(custom and custom.strip_image_path),
        has_stamp_image=bool(custom and custom.stamp_image_path),
        stamp_style=custom.stamp_style if custom else None,
        notification_title=custom.notification_title if custom else None,
        program_type=progress[0],
        stamp_threshold=progress[1],
    )


async def stamp_progress(
    db: AsyncSession, merchant_id: UUID
) -> tuple[ProgramType, int | None]:
    threshold = (
        select(func.min(Reward.points_required))
        .where(
            Reward.merchant_id == merchant_id,
            Reward.is_active,
            Reward.program_type == ProgramType.STAMPS,
        )
        .scalar_subquery()
    )
    unit, value = (
        await db.execute(
            select(LoyaltySettings.program_type, threshold).where(
                LoyaltySettings.merchant_id == merchant_id
            )
        )
    ).one()
    return unit, value if unit == ProgramType.STAMPS else None


async def read(
    db: AsyncSession, actor: UserSession, merchant: UUID, branch: UUID
) -> BranchDesignResponse:
    async with db.begin():
        snapshot = await _snapshot(db, actor, merchant, branch, write=False)
        return _response(*snapshot, await stamp_progress(db, merchant))


async def design_image(
    shop: Merchant,
    design: CardDesign,
    custom: BranchCardDesign | None,
    kind: Literal["logo", "strip", "stamp"],
) -> bytes:
    if kind == "stamp":
        collection, ref = BRANCH_STAMPS, custom.stamp_image_path if custom else None
    elif kind == "logo":
        collection, ref = (
            (BRANCH_LOGOS, custom.logo_path)
            if custom and custom.logo_path
            else ("merchant-logos", shop.logo)
        )
    else:
        collection, ref = (
            (BRANCH_STRIPS, custom.strip_image_path)
            if custom and custom.strip_image_path
            else (STRIPS, design.strip_image_path)
        )
    payload = await _read_asset(collection, shop.id, ref)
    if payload is None:
        raise HTTPException(404, "Card image not found.")
    return payload


async def asset(
    db: AsyncSession,
    actor: UserSession,
    merchant: UUID,
    branch: UUID,
    kind: Literal["logo", "strip", "stamp"],
) -> bytes:
    async with db.begin():
        shop, design, custom = await _snapshot(db, actor, merchant, branch, write=False)
    return await design_image(shop, design, custom, kind)


async def _cleanup(
    db: AsyncSession, merchant: UUID, branch: UUID, files: dict[str, str]
) -> None:
    if not files:
        return
    try:
        async with db.begin():
            current = await db.get(BranchCardDesign, branch, populate_existing=True)
            for field, name in files.items():
                if (
                    current is None
                    or current.merchant_id != merchant
                    or getattr(current, field) != name
                ):
                    await to_thread.run_sync(
                        remove_image, _ASSETS[field], merchant, name
                    )
    except (OSError, ValueError, SQLAlchemyError):
        log_event(logging.WARNING, "branch_wallet_asset_cleanup_failed")


async def save(
    db: AsyncSession,
    actor: UserSession,
    merchant: UUID,
    branch: UUID,
    changes: BranchDesignChanges,
    logo: UploadFile | None,
    strip: UploadFile | None,
    stamp: UploadFile | None = None,
) -> BranchDesignResponse:
    uploads = {"logo_path": logo, "strip_image_path": strip, "stamp_image_path": stamp}
    payloads = {
        field: await normalize_upload(
            file,
            "card image",
            max_dimension=512 if field == "stamp_image_path" else 4096,
        )
        for field, file in uploads.items()
        if file is not None
    }
    if (
        (logo and changes.remove_logo)
        or (strip and changes.remove_strip)
        or (stamp and changes.remove_stamp)
    ):
        raise HTTPException(422, "Choose either replacement or reset for each image.")
    added: dict[str, str] = {}
    replaced: dict[str, str] = {}
    try:
        async with db.begin():
            shop, default, custom = await _snapshot(
                db, actor, merchant, branch, write=True
            )
            old = custom or default
            values = bilingual_values(
                changes.model_dump(
                    exclude_unset=True,
                    exclude={"remove_logo", "remove_strip", "remove_stamp"},
                ),
                previous=old,
                required=("card_title",),
            )
            updated = {
                field: value
                for field, value in values.items()
                if getattr(old, field, None) != value
            }
            for field, reset in (
                ("logo_path", changes.remove_logo),
                ("strip_image_path", changes.remove_strip),
                ("stamp_image_path", changes.remove_stamp),
            ):
                previous = getattr(custom, field) if custom else None
                if field in payloads:
                    new = f"{uuid4().hex}.png"
                    added[field] = new
                    await to_thread.run_sync(
                        write_image, _ASSETS[field], merchant, new, payloads[field]
                    )
                    updated[field] = new
                elif reset and previous:
                    updated[field] = None
                if field in updated and previous:
                    replaced[field] = previous
            if updated:
                if custom is None:
                    custom = BranchCardDesign(
                        merchant_id=merchant,
                        branch_id=branch,
                        **{
                            key: getattr(default, key)
                            for key in (
                                "card_title",
                                "card_title_ar",
                                "card_title_en",
                                "background_color",
                                "foreground_color",
                                "label_color",
                            )
                        },
                    )
                    db.add(custom)
                for field, value in updated.items():
                    setattr(custom, field, value)
                await db.flush()
                await db.refresh(custom, ["updated_at"])
                await db.execute(_QUEUE_APPLE, {"merchant": merchant, "branch": branch})
                if (await stamp_progress(db, merchant))[0] == ProgramType.STAMPS:
                    await db.execute(
                        _QUEUE_GOOGLE_OBJECTS, {"merchant": merchant, "branch": branch}
                    )
                if settings.GOOGLE_WALLET_ENABLED or await db.scalar(
                    select(GoogleClass.id).where(
                        GoogleClass.merchant_id == merchant,
                        GoogleClass.branch_id == branch,
                    )
                ):
                    target = await ensure_google_class(db, merchant, branch)
                    await db.execute(
                        update(GoogleClass)
                        .where(GoogleClass.id == target)
                        .values(
                            update_tag=GoogleClass.update_tag + 1,
                            updated_at=func.clock_timestamp(),
                        )
                    )
                    await _enqueue(db, GoogleClass, merchant, target)
                record(
                    db,
                    actor_user_id=actor.profile.id,
                    merchant_id=merchant,
                    branch_id=branch,
                    action="wallet_design.branch_updated",
                    entity_type="branch_card_design",
                    entity_id=branch,
                    details={"fields": sorted(updated)},
                )
            return _response(shop, default, custom, await stamp_progress(db, merchant))
    except BaseException:
        with CancelScope(shield=True):
            await _cleanup(db, merchant, branch, added)
        raise
    finally:
        with CancelScope(shield=True):
            await _cleanup(db, merchant, branch, replaced)

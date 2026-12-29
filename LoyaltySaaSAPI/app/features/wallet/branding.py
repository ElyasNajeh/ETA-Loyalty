import logging
from uuid import UUID, uuid4

from anyio import CancelScope, to_thread
from fastapi import HTTPException, UploadFile
from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import log_event
from app.features.audit.service import record
from app.features.auth.dependency import UserSession
from app.features.authorization.registry import CUSTOMERS_VIEW, RoleName
from app.features.authorization.staff import (
    lock_owner_merchant,
    lock_role_session,
    lock_staff_scope,
)
from app.features.authorization.tenant import lock_merchant
from app.features.customers.service import scoped_customer
from app.features.loyalty.model import LoyaltySettings, ProgramType
from app.features.subscriptions.access import covered
from app.features.wallet.model import (
    CardDesign,
    GoogleClass,
    GoogleObject,
    JobStatus,
    WalletJob,
    WalletPass,
    WalletRegistration,
)
from app.features.wallet.schema import (
    DesignPatch,
    DesignResponse,
    GoogleWalletStatus,
    WalletStatus,
)
from app.features.wallet.service import STRIPS
from app.shared.bilingual import bilingual_values
from app.shared.images import normalize_upload, read_image, remove_image, write_image


def _audit(
    db: AsyncSession, actor: UserSession, merchant_id: UUID, action: str, **details
) -> None:
    record(
        db,
        actor_user_id=actor.profile.id,
        merchant_id=merchant_id,
        branch_id=None,
        action=f"wallet_design.{action}",
        entity_type="card_design",
        entity_id=merchant_id,
        details=details,
    )


async def _design(
    db: AsyncSession, actor: UserSession, merchant_id: UUID, *, write: bool = False
) -> CardDesign:
    if actor.profile.role == RoleName.SUPER_ADMIN and not write:
        await lock_role_session(db, actor.claims, RoleName.SUPER_ADMIN)
        await lock_merchant(db, merchant_id, exclusive=False, active_only=False)
    else:
        await lock_owner_merchant(
            db, merchant_id, actor.claims, exclusive=write, operational=write
        )
    return (
        await db.scalars(
            select(CardDesign).where(CardDesign.merchant_id == merchant_id)
        )
    ).one()


async def get_design(
    db: AsyncSession, actor: UserSession, merchant_id: UUID
) -> DesignResponse:
    async with db.begin():
        design = await _design(db, actor, merchant_id)
        if actor.profile.role == RoleName.SUPER_ADMIN:
            _audit(db, actor, merchant_id, "support_view")
    return DesignResponse.from_design(design)


async def update_design(
    db: AsyncSession, actor: UserSession, merchant_id: UUID, data: DesignPatch
) -> DesignResponse:
    async with db.begin():
        design = await _design(db, actor, merchant_id, write=True)
        values = bilingual_values(
            data.model_dump(exclude_unset=True),
            previous=design,
            required=("card_title",),
        )
        changes = {
            name: value
            for name, value in values.items()
            if getattr(design, name) != value
        }
        if changes:
            for name, value in changes.items():
                setattr(design, name, value)
            _audit(db, actor, merchant_id, "updated", fields=sorted(changes))
            await db.flush()
            await db.refresh(design, ["updated_at"])
            if (
                "background_color" in changes
                and await db.scalar(
                    select(LoyaltySettings.program_type).where(
                        LoyaltySettings.merchant_id == merchant_id
                    )
                )
                == ProgramType.STAMPS
            ):
                await db.execute(
                    select(func.wallet_queue_google(merchant_id, None, False, True))
                )
    return DesignResponse.from_design(design)


async def _remove_unreferenced(
    db: AsyncSession, merchant_id: UUID, reference: str
) -> None:
    try:
        async with db.begin():
            await lock_merchant(db, merchant_id, exclusive=False, active_only=False)
            current = await db.scalar(
                select(CardDesign.strip_image_path).where(
                    CardDesign.merchant_id == merchant_id
                )
            )
            if current != reference:
                await to_thread.run_sync(remove_image, STRIPS, merchant_id, reference)
    except Exception as exc:
        log_event(
            logging.WARNING, "wallet_strip_cleanup_failed", error=type(exc).__name__
        )


async def set_strip(
    db: AsyncSession,
    actor: UserSession,
    merchant_id: UUID,
    file: UploadFile | None,
) -> DesignResponse:
    payload = (
        await normalize_upload(file, "strip image", max_dimension=4096)
        if file is not None
        else None
    )
    reference = f"{uuid4().hex}.png" if payload is not None else None
    writing = False
    try:
        async with db.begin():
            design = await _design(db, actor, merchant_id, write=True)
            previous = design.strip_image_path
            if payload is not None:
                writing = True
                await to_thread.run_sync(
                    write_image, STRIPS, merchant_id, reference, payload
                )
            if previous != reference:
                design.strip_image_path = reference
                _audit(
                    db,
                    actor,
                    merchant_id,
                    "strip_replaced" if reference else "strip_removed",
                )
                await db.flush()
                await db.refresh(design, ["updated_at"])
    except BaseException:
        if writing:
            with CancelScope(shield=True):
                await _remove_unreferenced(db, merchant_id, reference)
        raise
    if previous is not None:
        with CancelScope(shield=True):
            await _remove_unreferenced(db, merchant_id, previous)
    return DesignResponse.from_design(design)


async def read_strip(db: AsyncSession, actor: UserSession, merchant_id: UUID) -> bytes:
    async with db.begin():
        design = await _design(db, actor, merchant_id)
        if design.strip_image_path:
            try:
                payload = await to_thread.run_sync(
                    read_image, STRIPS, merchant_id, design.strip_image_path
                )
            except (OSError, ValueError):
                log_event(logging.WARNING, "wallet_strip_unavailable")
            else:
                if actor.profile.role == RoleName.SUPER_ADMIN:
                    _audit(db, actor, merchant_id, "support_strip")
                return payload
    raise HTTPException(404, "Strip image not found.")


async def wallet_status(
    db: AsyncSession,
    actor: UserSession,
    customer_id: UUID,
    *,
    merchant_id: UUID | None = None,
) -> WalletStatus:
    async with db.begin():
        support = merchant_id is not None
        if support:
            await lock_role_session(db, actor.claims, RoleName.SUPER_ADMIN)
        else:
            staff = await lock_staff_scope(db, actor, CUSTOMERS_VIEW, operational=False)
            merchant_id = staff.merchant_id
        merchant = await lock_merchant(
            db, merchant_id, exclusive=False, active_only=not support
        )
        customer = await scoped_customer(db, merchant.id, customer_id)
        lookup = (
            await db.execute(
                select(
                    WalletPass.created_at,
                    exists().where(WalletRegistration.pass_id == WalletPass.id),
                ).where(
                    WalletPass.merchant_id == merchant.id,
                    WalletPass.customer_id == customer.id,
                )
            )
        ).one_or_none()
        if support:
            record(
                db,
                actor_user_id=actor.profile.id,
                merchant_id=merchant.id,
                branch_id=None,
                action="wallet_pass.support_view",
                entity_type="customer",
                entity_id=customer.id,
                details={},
            )
        return WalletStatus(
            pass_created_at=lookup[0] if lookup else None,
            device_registration_reported=lookup[1] if lookup else False,
            active=customer.is_active
            and merchant.is_active
            and bool(await db.scalar(select(covered(merchant.id)))),
            google=await _google_status(
                db, merchant.id, customer.id, customer.registration_branch_id
            ),
        )


async def _google_status(
    db: AsyncSession, merchant_id: UUID, customer_id: UUID, branch_id: UUID
) -> GoogleWalletStatus:
    last_job = (
        select(WalletJob.status)
        .where(WalletJob.google_object_id == GoogleObject.id)
        .order_by(WalletJob.created_at.desc(), WalletJob.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    assigned = (
        select(GoogleObject.class_ref)
        .where(
            GoogleObject.merchant_id == merchant_id,
            GoogleObject.customer_id == customer_id,
        )
        .correlate(None)
        .scalar_subquery()
    )
    preferred = (
        select(GoogleClass.id)
        .where(
            GoogleClass.merchant_id == merchant_id,
            or_(GoogleClass.branch_id == branch_id, GoogleClass.branch_id.is_(None)),
        )
        .order_by(GoogleClass.branch_id.desc().nulls_last())
        .limit(1)
        .correlate(None)
        .scalar_subquery()
    )
    row = (
        await db.execute(
            select(
                GoogleClass.created_at.label("class_created"),
                GoogleClass.review_status,
                GoogleObject.created_at.label("object_created"),
                GoogleObject.synced_tag,
                GoogleObject.update_tag,
                GoogleObject.issued_at,
                GoogleObject.has_users,
                last_job.label("last_job"),
            )
            .select_from(GoogleClass)
            .outerjoin(
                GoogleObject,
                (GoogleObject.class_ref == GoogleClass.id)
                & (GoogleObject.customer_id == customer_id),
            )
            .where(
                GoogleClass.merchant_id == merchant_id,
                GoogleClass.id == func.coalesce(assigned, preferred),
            )
        )
    ).one_or_none()
    sync = "not_created"
    if row and row.object_created:
        if row.synced_tag == row.update_tag:
            sync = "current"
        else:
            sync = "failed" if row.last_job == JobStatus.FAILED else "pending"
    return GoogleWalletStatus(
        available=settings.GOOGLE_WALLET_ENABLED,
        class_created_at=row.class_created if row else None,
        class_review=row.review_status if row else None,
        object_created_at=row.object_created if row else None,
        object_provisioned=bool(row and row.synced_tag is not None),
        last_save_link_at=row.issued_at if row else None,
        last_reported_has_users=row.has_users if row else None,
        synchronization=sync,
    )

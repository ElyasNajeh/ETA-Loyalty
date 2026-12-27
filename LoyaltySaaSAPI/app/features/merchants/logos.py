import logging
from uuid import UUID, uuid4

from anyio import to_thread
from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import log_event
from app.features.auth.dependency import UserSession
from app.features.authorization.registry import RoleName
from app.features.authorization.staff import lock_owner_merchant, lock_role_session
from app.features.authorization.tenant import lock_merchant
from app.features.merchants.branding import lock_employee_branding_scope
from app.features.merchants.model import Merchant
from app.features.merchants.schema import MerchantResponse
from app.shared import crud
from app.shared.images import normalize_upload, read_image, remove_image, write_image

_COLLECTION = "merchant-logos"


async def _remove_unreferenced(
    db: AsyncSession, merchant_id: UUID, reference: str
) -> None:
    # References are generated once and never accepted as API input. A failed database
    # check is treated conservatively, even if the original operation raised on commit.
    try:
        async with db.begin():
            current = await db.scalar(
                select(Merchant.logo)
                .where(Merchant.id == merchant_id)
                .with_for_update(read=True)
            )
            if current != reference:
                await to_thread.run_sync(
                    remove_image, _COLLECTION, merchant_id, reference
                )
    except Exception as exc:
        log_event(
            logging.WARNING, "merchant_logo_cleanup_failed", error=type(exc).__name__
        )


async def replace_logo(
    db: AsyncSession,
    merchant_id: UUID,
    file: UploadFile,
    *,
    actor: UserSession,
) -> MerchantResponse:
    normalized = await normalize_upload(file, "logo")
    reference = f"{uuid4().hex}.png"
    started_writing = False
    try:
        async with db.begin():
            if actor.profile.role == RoleName.MERCHANT_OWNER:
                merchant = await lock_owner_merchant(
                    db, merchant_id, actor.claims, exclusive=True
                )
            else:
                await lock_role_session(db, actor.claims, RoleName.SUPER_ADMIN)
                merchant = await lock_merchant(
                    db, merchant_id, exclusive=True, active_only=False
                )
            old_reference = merchant.logo
            started_writing = True
            await to_thread.run_sync(
                write_image, _COLLECTION, merchant_id, reference, normalized
            )
            await crud.update(
                db, merchant, {"logo": reference}, allowed_fields={"logo"}
            )
    except Exception:
        if started_writing:
            await _remove_unreferenced(db, merchant_id, reference)
        raise

    if old_reference is not None:
        await _remove_unreferenced(db, merchant_id, old_reference)
    return MerchantResponse.model_validate(merchant)


async def read_logo(
    db: AsyncSession, merchant_id: UUID, *, actor: UserSession
) -> bytes:
    async with db.begin():
        if actor.profile.role == RoleName.MERCHANT_OWNER:
            merchant = await lock_owner_merchant(
                db, merchant_id, actor.claims, operational=False
            )
        else:
            merchant = await lock_merchant(
                db, merchant_id, exclusive=False, active_only=False
            )
        return await read_merchant_logo_asset(merchant_id, merchant.logo)


async def read_employee_logo(db: AsyncSession, actor: UserSession) -> bytes:
    async with db.begin():
        merchant_id, _ = await lock_employee_branding_scope(db, actor)
        reference = await db.scalar(
            select(Merchant.logo).where(Merchant.id == merchant_id)
        )
        return await read_merchant_logo_asset(merchant_id, reference)


async def read_merchant_logo_asset(merchant_id: UUID, reference: str | None) -> bytes:
    if reference is not None:
        try:
            return await to_thread.run_sync(
                read_image, _COLLECTION, merchant_id, reference
            )
        except (OSError, ValueError):
            log_event(logging.WARNING, "merchant_logo_unavailable")
    raise HTTPException(404, "Merchant logo not found.")

import logging
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
from secrets import compare_digest, token_hex, token_urlsafe
from uuid import UUID

from anyio import CapacityLimiter, to_thread
from cryptography.fernet import InvalidToken
from fastapi import HTTPException, Response
from sqlalchemy import delete, exists, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import log_event
from app.features.customers.model import Customer
from app.features.customers.proof import resolve_customer_proof
from app.features.loyalty.model import LoyaltySettings, ProgramType
from app.features.marketing.apple import latest_offer
from app.features.merchants.model import Merchant
from app.features.rewards.value import customer_voucher
from app.features.subscriptions.access import covered
from app.features.subscriptions.model import Subscription
from app.features.wallet.activity import activity, latest_movement
from app.features.wallet.model import (
    BRANCH_LOGOS,
    BRANCH_STAMPS,
    BRANCH_STRIPS,
    BranchCardDesign,
    CardDesign,
    WalletDevice,
    WalletPass,
    WalletRegistration,
)
from app.features.wallet.passkit import (
    Credentials,
    PassContent,
    earning_rules,
    earning_rules_ar,
    sign_pass,
)
from app.features.wallet.proximity import apple_relevance, pass_locations
from app.shared.images import read_image

PASS_MEDIA = "application/vnd.apple.pkpass"
STRIPS = "wallet-strips"
_generation_slots = CapacityLimiter(4)


def authenticated(
    wallet_pass: WalletPass | None, authorization: str, credentials: Credentials
) -> WalletPass:
    scheme, _, token = authorization.partition(" ")
    if (
        wallet_pass is None
        or scheme.lower() != "applepass"
        or len(token) != 43
        or not token.isascii()
    ):
        raise HTTPException(401, "Unauthorized.")
    try:
        actual = credentials.decrypt_token(
            wallet_pass.serial_number, wallet_pass.authentication_token
        )
    except InvalidToken:
        log_event(logging.ERROR, "wallet_token_decryption_failed")
        raise HTTPException(503, "Wallet unavailable.") from None
    if not compare_digest(actual, token):
        raise HTTPException(401, "Unauthorized.")
    return wallet_pass


async def _read_asset(
    collection: str, merchant_id: UUID, reference: str | None
) -> bytes | None:
    if reference is not None:
        try:
            return await to_thread.run_sync(
                read_image, collection, merchant_id, reference
            )
        except (OSError, ValueError):
            log_event(
                logging.WARNING, "wallet_image_unavailable", collection=collection
            )
    return None


async def _content(db: AsyncSession, pass_id: UUID) -> tuple[PassContent, datetime]:
    # One MVCC snapshot supplies all database content. The merchant share lock
    # held by the caller keeps referenced originals available while reading them.
    (
        wallet_pass,
        customer,
        merchant,
        design,
        custom,
        program,
        locations,
        subscribed,
        offer,
        movement,
        voucher,
    ) = (
        await db.execute(
            select(
                WalletPass,
                Customer,
                Merchant,
                CardDesign,
                BranchCardDesign,
                LoyaltySettings,
                pass_locations(
                    Merchant.id,
                    preferred=Customer.registration_branch_id,
                    customer_enabled=Customer.proximity_notifications_enabled,
                ),
                covered(Merchant.id),
                latest_offer(Customer.merchant_id, Customer.id),
                latest_movement()
                if settings.APPLE_WALLET_BALANCE_NOTIFICATIONS
                else None,
                customer_voucher(),
            )
            .join(
                Customer,
                (Customer.id == WalletPass.customer_id)
                & (Customer.merchant_id == WalletPass.merchant_id),
            )
            .join(Merchant, Merchant.id == WalletPass.merchant_id)
            .join(CardDesign, CardDesign.merchant_id == Merchant.id)
            .outerjoin(
                BranchCardDesign,
                (BranchCardDesign.merchant_id == Customer.merchant_id)
                & (BranchCardDesign.branch_id == Customer.registration_branch_id),
            )
            .join(LoyaltySettings, LoyaltySettings.merchant_id == Merchant.id)
            .where(WalletPass.id == pass_id)
            .execution_options(populate_existing=True)
        )
    ).one()
    logo = (
        await _read_asset(BRANCH_LOGOS, merchant.id, custom.logo_path)
        if custom and custom.logo_path
        else await _read_asset("merchant-logos", merchant.id, merchant.logo)
    )
    strip = (
        await _read_asset(BRANCH_STRIPS, merchant.id, custom.strip_image_path)
        if custom and custom.strip_image_path
        else await _read_asset(STRIPS, merchant.id, design.strip_image_path)
    )
    stamp_image = (
        await _read_asset(BRANCH_STAMPS, merchant.id, custom.stamp_image_path)
        if custom
        and program.program_type == ProgramType.STAMPS
        and custom.stamp_image_path
        else None
    )
    design = custom or design
    content = PassContent(
        serial=wallet_pass.serial_number,
        encrypted_token=wallet_pass.authentication_token,
        merchant_name=merchant.name,
        merchant_slug=merchant.slug,
        merchant_phone=merchant.phone,
        merchant_description=merchant.description,
        customer_name=customer.full_name,
        points=customer.points_balance,
        voucher=voucher,
        activity=activity(movement, program.program_type, customer.points_balance),
        loyalty_code=customer.loyalty_code,
        active=customer.is_active and merchant.is_active and subscribed,
        title=design.card_title,
        background=design.background_color,
        foreground=design.foreground_color,
        label=design.label_color,
        earning_rules=earning_rules(program),
        earning_rules_ar=earning_rules_ar(program),
        program_type=program.program_type,
        logo=logo,
        strip=strip,
        relevance=apple_relevance(locations, merchant.name),
        title_ar=design.card_title_ar,
        merchant_name_ar=merchant.name_ar,
        merchant_description_ar=merchant.description_ar,
        stamp_style=custom.stamp_style if custom else None,
        stamp_image=stamp_image,
        notification_title=custom.notification_title if custom else None,
        offer=offer
        if (
            customer.is_active
            and merchant.is_active
            and subscribed
            and merchant.marketing_enabled
            and settings.APPLE_PROMOTIONAL_DELIVERY_ENABLED
        )
        else None,
    )
    return content, wallet_pass.http_revision_at


def _conditional_headers(
    version: datetime, modified_since: str
) -> tuple[dict[str, str], bool]:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    # Two content updates in one second have distinct logical dates. Until the
    # clock catches up, advertise a real HTTP date and always send the content.
    headers = {"Last-Modified": format_datetime(min(version, now), usegmt=True)}
    try:
        requested = parsedate_to_datetime(modified_since)
    except (ValueError, OverflowError, TypeError):
        return headers, False
    return headers, requested == version and version <= now


async def _signed_response(
    content: PassContent, credentials: Credentials, headers: dict[str, str]
) -> Response:
    payload = await to_thread.run_sync(sign_pass, content, credentials)
    headers["Content-Disposition"] = 'attachment; filename="loyalty.pkpass"'
    return Response(payload, media_type=PASS_MEDIA, headers=headers)


async def issue(
    db: AsyncSession, credentials: Credentials, slug: str, proof: str
) -> Response:
    invalid = HTTPException(401, "A valid customer proof is required.")
    if not proof:
        raise invalid
    async with _generation_slots:
        async with db.begin():
            merchant_id = await db.scalar(
                select(Merchant.id).where(Merchant.slug == slug)
            )
            if merchant_id is None:
                raise invalid
            customer_id = await resolve_customer_proof(
                db, proof, merchant_id, lock=True
            )
            if customer_id is None:
                raise invalid
            existing = select(WalletPass.id).where(
                WalletPass.merchant_id == merchant_id,
                WalletPass.customer_id == customer_id,
            )
            pass_id = await db.scalar(existing)
            if pass_id is None:
                serial = token_hex(16)
                pass_id = await db.scalar(
                    insert(WalletPass)
                    .values(
                        merchant_id=merchant_id,
                        customer_id=customer_id,
                        serial_number=serial,
                        authentication_token=credentials.encrypt_token(
                            serial, token_urlsafe(32)
                        ),
                    )
                    .on_conflict_do_nothing(
                        index_elements=[WalletPass.merchant_id, WalletPass.customer_id]
                    )
                    .returning(WalletPass.id)
                )
                if pass_id is None:
                    pass_id = (await db.scalars(existing)).one()
            content, version = await _content(db, pass_id)
        headers, _ = _conditional_headers(version, "")
        return await _signed_response(content, credentials, headers)


async def download(
    db: AsyncSession,
    credentials: Credentials,
    serial: str,
    authorization: str,
    modified_since: str,
) -> Response:
    async with _generation_slots:
        async with db.begin():
            wallet_pass = await find_pass(db, credentials, serial, authorization)
            await db.scalar(
                select(Merchant.id)
                .where(Merchant.id == wallet_pass.merchant_id)
                .with_for_update(read=True)
            )
            # Check against a fresh version after the merchant lock and again
            # against the content snapshot if a customer change races the read.
            transition_due = (
                select(Subscription.id)
                .where(
                    Subscription.merchant_id == wallet_pass.merchant_id,
                    Subscription.expiration_processed_at.is_(None),
                    Subscription.expires_at <= func.statement_timestamp(),
                )
                .exists()
            )
            version, awaiting_transition = (
                await db.execute(
                    select(WalletPass.http_revision_at, transition_due).where(
                        WalletPass.id == wallet_pass.id
                    )
                )
            ).one()
            headers, unchanged = _conditional_headers(version, modified_since)
            if unchanged and not awaiting_transition:
                return Response(status_code=304, headers=headers)
            content, version = await _content(db, wallet_pass.id)
        headers, _ = _conditional_headers(version, "")
        return await _signed_response(content, credentials, headers)


async def find_pass(
    db: AsyncSession, credentials: Credentials, serial: str, authorization: str
) -> WalletPass:
    wallet_pass = await db.scalar(
        select(WalletPass).where(WalletPass.serial_number == serial)
    )
    return authenticated(wallet_pass, authorization, credentials)


async def register_device(
    db: AsyncSession,
    credentials: Credentials,
    serial: str,
    authorization: str,
    library_id: str,
    push_token: str,
) -> bool:
    async with db.begin():
        wallet_pass = await find_pass(db, credentials, serial, authorization)
        # The same device lock serializes refresh, unregistration and APNs cleanup.
        current = (
            await db.execute(
                select(WalletDevice.id, WalletDevice.push_token)
                .where(
                    WalletDevice.device_library_identifier == library_id,
                )
                .with_for_update()
            )
        ).one_or_none()
        token_refreshed = current is None or current.push_token != push_token
        if current is None:
            statement = insert(WalletDevice).values(
                device_library_identifier=library_id, push_token=push_token
            )
            device = (
                await db.scalars(
                    statement.on_conflict_do_update(
                        index_elements=[WalletDevice.device_library_identifier],
                        set_={
                            "push_token": push_token,
                            "updated_at": func.clock_timestamp(),
                        },
                    ).returning(WalletDevice.id)
                )
            ).one()
        else:
            device = current.id
            await db.execute(
                update(WalletDevice)
                .where(WalletDevice.id == device)
                .values(
                    push_token=push_token,
                    updated_at=func.clock_timestamp(),
                )
            )
        registered = await db.scalar(
            insert(WalletRegistration)
            .values(device_id=device, pass_id=wallet_pass.id)
            .on_conflict_do_nothing()
            .returning(WalletRegistration.pass_id)
        )
        if registered is not None or token_refreshed:
            # Catch up changes between download and installation, or sent to a
            # previous push token, if the pass has a newer content revision.
            await db.execute(
                select(
                    func.wallet_queue_updates(
                        wallet_pass.merchant_id, wallet_pass.customer_id, False
                    )
                )
            )
    return registered is not None


async def unregister_device(
    db: AsyncSession,
    credentials: Credentials,
    serial: str,
    authorization: str,
    library_id: str,
) -> None:
    async with db.begin():
        wallet_pass = await find_pass(db, credentials, serial, authorization)
        device = await db.scalar(
            select(WalletDevice.id)
            .where(WalletDevice.device_library_identifier == library_id)
            .with_for_update()
        )
        if device is not None:
            await db.execute(
                delete(WalletRegistration).where(
                    WalletRegistration.device_id == device,
                    WalletRegistration.pass_id == wallet_pass.id,
                )
            )
            await db.execute(
                delete(WalletDevice).where(
                    WalletDevice.id == device,
                    ~exists().where(WalletRegistration.device_id == device),
                )
            )


async def updated_passes(
    db: AsyncSession, library_id: str, since: int
) -> tuple[list[str], int] | None:
    async with db.begin():
        rows = (
            await db.execute(
                select(WalletPass.serial_number, WalletPass.update_tag)
                .select_from(WalletDevice)
                .join(
                    WalletRegistration, WalletRegistration.device_id == WalletDevice.id
                )
                .join(WalletPass, WalletPass.id == WalletRegistration.pass_id)
                .where(
                    WalletDevice.device_library_identifier == library_id,
                    WalletPass.update_tag > since,
                )
            )
        ).all()
    if not rows:
        return None
    return [row.serial_number for row in rows], max(row.update_tag for row in rows)

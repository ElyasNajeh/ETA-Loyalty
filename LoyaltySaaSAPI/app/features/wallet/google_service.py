import asyncio
import json
import re
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from secrets import token_hex
from uuid import UUID

from anyio import CapacityLimiter, to_thread
from fastapi import HTTPException
from PIL import Image, ImageOps
from redis.asyncio import Redis
from redis.exceptions import LockError, RedisError
from sqlalchemy import case, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import API_V1_PREFIX, settings
from app.core.redis import reserve_daily_slot
from app.features.branches.model import Branch
from app.features.customers.model import Customer
from app.features.customers.proof import resolve_customer_proof
from app.features.loyalty.model import LoyaltySettings, ProgramType
from app.features.merchants.model import Merchant
from app.features.rewards.value import customer_voucher
from app.features.subscriptions.access import covered, require_coverage
from app.features.wallet.activity import Activity, activity, latest_movement
from app.features.wallet.google import (
    AMBIGUOUS_ERRORS,
    GoogleError,
    GoogleWallet,
    class_review_failure,
    localized_string,
    review_status,
)
from app.features.wallet.identities import ensure_google_class
from app.features.wallet.model import (
    ACTIVE_JOBS,
    BRANCH_LOGOS,
    BRANCH_STAMPS,
    BRANCH_STRIPS,
    BranchCardDesign,
    CardDesign,
    GoogleClass,
    GoogleObject,
    WalletJob,
)
from app.features.wallet.passkit import (
    _decode_asset,
    _default_icon,
    earning_rules,
    stamp_artwork,
)
from app.features.wallet.proximity import google_locations, pass_locations
from app.features.wallet.service import STRIPS, _read_asset

ASSET_PATH = "/public/merchants/{slug}/wallet-assets/{kind}/{version}"
_DEFAULT_LOGO = "default-v1"
_asset_slots = CapacityLimiter(4)
_INVALID_PROOF = "A valid customer proof is required."
_IDENTITY = re.compile(r"([0-9]+)[.](class|object)-[0-9a-f]{32}")


@dataclass(frozen=True)
class SyncResult:
    resource_id: str
    review: str | None = None
    class_target: UUID | None = None


def _asset_url(merchant: Merchant, kind: str, reference: str) -> str:
    return (
        settings.GOOGLE_WALLET_ASSET_BASE_URL.rstrip("/")
        + API_V1_PREFIX
        + ASSET_PATH.format(
            slug=merchant.slug,
            kind=kind,
            version=reference,
        )
    )


def _image(url: str, label: str) -> dict:
    return {
        "sourceUri": {"uri": url},
        "contentDescription": {
            "defaultValue": {"language": "en-US", "value": label},
        },
    }


def class_content(
    identity: GoogleClass,
    merchant: Merchant,
    design: CardDesign,
    program: LoyaltySettings,
    locations: list[dict] | None = None,
    custom: BranchCardDesign | None = None,
) -> dict:
    logo_kind, logo_ref = (
        ("branch-logo", custom.logo_path)
        if custom and custom.logo_path
        else ("logo", merchant.logo or _DEFAULT_LOGO)
    )
    strip_kind, strip_ref = (
        ("branch-strip", custom.strip_image_path)
        if custom and custom.strip_image_path
        else ("strip", design.strip_image_path)
    )
    appearance = custom or design
    earning_label = (
        "Earning stamps"
        if program.program_type == ProgramType.STAMPS
        else "Earning points"
    )
    details = [
        {"id": "earning", "header": earning_label, "body": earning_rules(program)}
    ]
    if merchant.description:
        about = {"id": "about", "header": "About"}
        if merchant.description_ar is None:
            about["body"] = merchant.description
        else:
            about["localizedBody"] = localized_string(
                merchant.description, merchant.description_ar
            )
        details.append(about)
    if merchant.phone:
        details.append({"id": "phone", "header": "Phone", "body": merchant.phone})
    payload = {
        "id": identity.class_id,
        "issuerName": merchant.name,
        "programName": appearance.card_title,
        "programLogo": _image(
            _asset_url(merchant, logo_kind, logo_ref), "Merchant logo"
        ),
        "heroImage": (
            _image(_asset_url(merchant, strip_kind, strip_ref), "Merchant card artwork")
            if strip_ref
            else None
        ),
        "hexBackgroundColor": appearance.background_color,
        "textModulesData": details,
        "merchantLocations": google_locations(locations) if merchant.is_active else [],
        "homepageUri": {
            "uri": f"{settings.PUBLIC_BASE_URL.rstrip('/')}/rewards/{merchant.slug}",
            "description": "Rewards",
        },
    }
    if merchant.name_ar is not None:
        payload["localizedIssuerName"] = localized_string(
            merchant.name, merchant.name_ar
        )
    if appearance.card_title_ar is not None:
        payload["localizedProgramName"] = localized_string(
            appearance.card_title, appearance.card_title_ar
        )
    return payload


def object_content(
    identity: GoogleObject,
    program: GoogleClass,
    customer: Customer,
    active: bool,
    unit: ProgramType = ProgramType.POINTS,
    stamp_image_url: str | None = None,
    event: Activity | None = None,
    locations: list[dict] | None = None,
    voucher: dict[str, str] | None = None,
) -> dict:
    details = []
    if event and active:
        # Google chooses the push copy. Keep the exact movement on the object only.
        detail = {"id": "latest-transaction"}
        if event.language:
            detail["header"] = (
                "آخر معاملة" if event.language == "ar" else "Latest transaction"
            )
            detail["body"] = event.text(event.language)
        else:
            detail["localizedHeader"] = localized_string(
                "Latest transaction", "آخر معاملة"
            )
            detail["localizedBody"] = localized_string(
                event.text("en"), event.text("ar")
            )
        details.append(detail)
    if active and voucher:
        details.append(
            {
                "id": "voucher-balance",
                "localizedHeader": localized_string(
                    "Available shopping voucher", "قسيمة شرائية متاحة"
                ),
                "body": f"{voucher['amount']} {voucher['currency']}",
            }
        )
    return {
        "id": identity.object_id,
        "merchantLocations": google_locations(locations) if active else [],
        "textModulesData": details,
        "classId": program.class_id,
        "state": "ACTIVE" if active else "INACTIVE",
        "accountName": customer.full_name,
        "barcode": {"type": "QR_CODE", "value": customer.loyalty_code},
        "heroImage": _image(stamp_image_url, "Stamp card progress")
        if stamp_image_url
        else None,
        "loyaltyPoints": {
            "label": "Stamps" if unit == ProgramType.STAMPS else "Points",
            **(
                {"localizedLabel": localized_string("Stamps", "الأختام")}
                if unit == ProgramType.STAMPS
                else {}
            ),
            "balance": {"string": str(customer.points_balance)},
        },
    }


def _stamp_version(design: CardDesign | BranchCardDesign) -> str:
    style = design.stamp_style if isinstance(design, BranchCardDesign) else None
    image = design.stamp_image_path if isinstance(design, BranchCardDesign) else None
    visual = json.dumps(
        [2, design.background_color, style, _stamp_positions(design), image],
        sort_keys=True,
    )
    return sha256(visual.encode()).hexdigest()[:16]


def _stamp_positions(design: CardDesign | BranchCardDesign) -> int:
    style = design.stamp_style if isinstance(design, BranchCardDesign) else None
    return (style or {}).get("visible_positions", 10)


async def _enqueue(
    db: AsyncSession,
    model: type[GoogleClass] | type[GoogleObject],
    tenant: UUID,
    target: UUID,
    *,
    ambiguous: str | None = None,
) -> None:
    column = (
        WalletJob.google_class_id
        if model is GoogleClass
        else WalletJob.google_object_id
    )
    where = text(ACTIVE_JOBS + f" AND {column.key} IS NOT NULL")
    job = insert(WalletJob).values(
        {WalletJob.merchant_id: tenant, column: target, WalletJob.last_error: ambiguous}
    )
    if ambiguous:
        job = job.on_conflict_do_update(
            index_elements=[column], index_where=where, set_={"last_error": ambiguous}
        )
    else:
        job = job.on_conflict_do_nothing(index_elements=[column], index_where=where)
    await db.execute(job)


async def _snapshot(
    db: AsyncSession, model: type[GoogleClass] | type[GoogleObject], target: UUID
):
    if model is GoogleClass:
        identity, merchant, design, custom, program, locations, subscribed = (
            await db.execute(
                select(
                    GoogleClass,
                    Merchant,
                    CardDesign,
                    BranchCardDesign,
                    LoyaltySettings,
                    pass_locations(
                        Merchant.id, google=True, preferred=GoogleClass.branch_id
                    ),
                    _class_coverage(),
                )
                .join(Merchant, Merchant.id == GoogleClass.merchant_id)
                .join(CardDesign, CardDesign.merchant_id == Merchant.id)
                .outerjoin(
                    BranchCardDesign,
                    (BranchCardDesign.merchant_id == GoogleClass.merchant_id)
                    & (BranchCardDesign.branch_id == GoogleClass.branch_id),
                )
                .join(LoyaltySettings, LoyaltySettings.merchant_id == Merchant.id)
                .where(GoogleClass.id == target)
            )
        ).one()
        return (
            identity,
            class_content(identity, merchant, design, program, locations, custom),
            None,
            subscribed,
            subscribed and merchant.is_active,
        )
    (
        identity,
        program,
        customer,
        merchant,
        subscribed,
        unit,
        default,
        custom,
        movement,
        locations,
        voucher,
    ) = (
        await db.execute(
            select(
                GoogleObject,
                GoogleClass,
                Customer,
                Merchant,
                _customer_coverage(),
                LoyaltySettings.program_type,
                CardDesign,
                BranchCardDesign,
                latest_movement()
                if settings.GOOGLE_WALLET_BALANCE_NOTIFICATIONS
                else None,
                pass_locations(
                    Merchant.id,
                    google=True,
                    preferred=GoogleClass.branch_id,
                    overflow_for=Customer.registration_branch_id,
                ),
                customer_voucher(),
            )
            .join(GoogleClass, GoogleClass.id == GoogleObject.class_ref)
            .join(
                Customer,
                (Customer.id == GoogleObject.customer_id)
                & (Customer.merchant_id == GoogleObject.merchant_id),
            )
            .join(Merchant, Merchant.id == GoogleObject.merchant_id)
            .join(CardDesign, CardDesign.merchant_id == GoogleObject.merchant_id)
            .outerjoin(
                BranchCardDesign,
                (BranchCardDesign.merchant_id == Customer.merchant_id)
                & (BranchCardDesign.branch_id == Customer.registration_branch_id),
            )
            .join(
                LoyaltySettings, LoyaltySettings.merchant_id == GoogleObject.merchant_id
            )
            .where(GoogleObject.id == target)
        )
    ).one()
    active = merchant.is_active and customer.is_active
    artwork = None
    if active and subscribed and unit == ProgramType.STAMPS:
        appearance = custom or default
        earned = min(customer.points_balance, _stamp_positions(appearance))
        revision = _stamp_version(appearance)
        artwork = _asset_url(
            merchant,
            "stamp-art",
            f"{customer.registration_branch_id.hex}-{revision}-{earned}",
        )
    return (
        identity,
        object_content(
            identity,
            program,
            customer,
            active,
            unit,
            artwork,
            activity(movement, unit, customer.points_balance) if subscribed else None,
            locations if subscribed else None,
            voucher if subscribed else None,
        ),
        program.id,
        subscribed,
        active and subscribed,
    )


def _customer_coverage():
    return (
        select(Branch.id)
        .where(
            Branch.id == Customer.registration_branch_id,
            Branch.is_active,
            covered(Customer.merchant_id, Branch.id),
        )
        .exists()
    )


def _class_coverage():
    return case(
        (GoogleClass.branch_id.is_(None), covered(GoogleClass.merchant_id)),
        else_=select(Branch.id)
        .where(
            Branch.id == GoogleClass.branch_id,
            Branch.merchant_id == GoogleClass.merchant_id,
            Branch.is_active,
            covered(GoogleClass.merchant_id, Branch.id),
        )
        .exists(),
    )


async def sync_resource(
    db: AsyncSession,
    client: GoogleWallet,
    redis: Redis,
    model: type[GoogleClass] | type[GoogleObject],
    target: UUID,
    *,
    issuing: bool = False,
) -> SyncResult:
    stage = "class_sync" if model is GoogleClass else "object_sync"
    key = google_resource_key(target)
    try:
        async with redis.lock(key, timeout=120, blocking_timeout=2):
            if await redis.exists(f"{key}:settling"):
                raise GoogleError("GOOGLE_RECONCILIATION_PENDING", retry_after=30)
            async with db.begin():
                (
                    identity,
                    desired,
                    class_target,
                    subscribed,
                    operational,
                ) = await _snapshot(db, model, target)
                tag, tenant = identity.update_tag, identity.merchant_id
                if issuing:
                    await require_coverage(db, tenant)
                    if not operational:
                        raise HTTPException(401, _INVALID_PROOF)
            ids = [desired["id"]] + (
                [desired["classId"]] if model is GoogleObject else []
            )
            if any(
                (match := _IDENTITY.fullmatch(value)) is None
                or match[1] != settings.GOOGLE_WALLET_ISSUER_ID
                for value in ids
            ):
                raise GoogleError("GOOGLE_ISSUER_MISMATCH")

            async def check_revision() -> None:
                async with db.begin():
                    if model is GoogleObject:
                        check = (
                            select(GoogleObject.update_tag, _customer_coverage())
                            .join(
                                Customer,
                                (Customer.id == GoogleObject.customer_id)
                                & (Customer.merchant_id == GoogleObject.merchant_id),
                            )
                            .where(GoogleObject.id == target)
                        )
                    else:
                        check = select(GoogleClass.update_tag, _class_coverage()).where(
                            GoogleClass.id == target
                        )
                    current = (await db.execute(check)).one_or_none()
                if current is None or tuple(current) != (tag, subscribed):
                    raise GoogleError("GOOGLE_NEWER_REVISION", retry_after=0)

            async def reserve_alert() -> int:
                return await reserve_daily_slot(redis, f"{key}:balance-alerts", 3)

            try:
                async with asyncio.timeout(50):
                    remote = await client.synchronize(
                        "loyaltyClass" if model is GoogleClass else "loyaltyObject",
                        desired,
                        allow_create=operational,
                        before_write=check_revision,
                        reserve_alert=reserve_alert,
                        notify_balance=operational
                        and not issuing
                        and settings.GOOGLE_WALLET_BALANCE_NOTIFICATIONS,
                    )
            except TimeoutError:
                await redis.set(f"{key}:settling", "1", ex=30)
                async with db.begin():
                    await _enqueue(
                        db, model, tenant, target, ambiguous="GOOGLE_TRANSPORT"
                    )
                raise GoogleError("GOOGLE_TRANSPORT", retry_after=30) from None
            except GoogleError as exc:
                if exc.retry_after is not None:
                    ambiguous = exc.code if exc.code in AMBIGUOUS_ERRORS else None
                    if ambiguous:
                        await redis.set(f"{key}:settling", "1", ex=30)
                    async with db.begin():
                        await _enqueue(db, model, tenant, target, ambiguous=ambiguous)
                raise
            review = review_status(remote) if model is GoogleClass else None
            observed = remote.get("hasUsers")
            fields = (
                {"review_status": review}
                if model is GoogleClass
                else {
                    "has_users": observed if type(observed) is bool else None,
                }
            )
            async with db.begin():
                latest = await db.scalar(
                    update(model)
                    .where(model.id == target, model.update_tag == tag)
                    .values(synced_tag=tag, **fields)
                    .returning(model.id)
                )
                if latest is None:
                    await _enqueue(db, model, tenant, target)
            if latest is None:
                raise GoogleError("GOOGLE_NEWER_REVISION", retry_after=0)
            return SyncResult(desired["id"], review, class_target)
    except GoogleError as exc:
        if exc.stage is None:
            exc.stage = stage
        raise
    except LockError:
        raise GoogleError("GOOGLE_RESOURCE_BUSY", retry_after=2, stage=stage) from None
    except RedisError:
        raise GoogleError(
            "GOOGLE_COORDINATION_UNAVAILABLE", retry_after=15, stage=stage
        ) from None


def google_resource_key(target: UUID) -> str:
    return f"loyaltysaas:wallet:{settings.APP_ENV}:google:{target.hex}"


async def _proof(db: AsyncSession, slug: str, proof: str):
    merchant = await db.scalar(select(Merchant.id).where(Merchant.slug == slug))
    customer = (
        await resolve_customer_proof(db, proof, merchant, lock=True)
        if merchant and proof
        else None
    )
    if customer is None:
        raise HTTPException(401, _INVALID_PROOF)
    return merchant, customer


async def _customer_class(db: AsyncSession, merchant: UUID, customer: UUID) -> UUID:
    current = await db.scalar(
        select(GoogleObject.class_ref).where(
            GoogleObject.merchant_id == merchant,
            GoogleObject.customer_id == customer,
        )
    )
    if current is not None:
        return current
    branch = await db.scalar(
        select(BranchCardDesign.branch_id)
        .join(
            Customer,
            (Customer.registration_branch_id == BranchCardDesign.branch_id)
            & (Customer.merchant_id == BranchCardDesign.merchant_id),
        )
        .where(Customer.id == customer, Customer.merchant_id == merchant)
    )
    return await ensure_google_class(db, merchant, branch)


async def issue(
    db: AsyncSession, client: GoogleWallet, redis: Redis, slug: str, proof: str
) -> str:
    async with db.begin():
        merchant, customer = await _proof(db, slug, proof)
        class_target = await _customer_class(db, merchant, customer)

    program = await sync_resource(
        db, client, redis, GoogleClass, class_target, issuing=True
    )
    if program.review != "APPROVED":
        raise class_review_failure(program.review)
    async with db.begin():
        if await _proof(db, slug, proof) != (merchant, customer):
            raise HTTPException(401, _INVALID_PROOF)
        if await _customer_class(db, merchant, customer) != class_target:
            raise GoogleError("GOOGLE_NEWER_REVISION", retry_after=0)
        query = select(GoogleObject.id).where(
            GoogleObject.merchant_id == merchant, GoogleObject.customer_id == customer
        )
        target = await db.scalar(query)
        if target is None:
            target = await db.scalar(
                insert(GoogleObject)
                .values(
                    merchant_id=merchant,
                    customer_id=customer,
                    class_ref=class_target,
                    object_id=f"{settings.GOOGLE_WALLET_ISSUER_ID}.object-{token_hex(16)}",
                )
                .on_conflict_do_nothing(
                    index_elements=[GoogleObject.merchant_id, GoogleObject.customer_id]
                )
                .returning(GoogleObject.id)
            )
            if target is None:
                target = (await db.scalars(query)).one()
            await _enqueue(db, GoogleObject, merchant, target)

    synced = await sync_resource(db, client, redis, GoogleObject, target, issuing=True)
    url = await to_thread.run_sync(client.save_url, synced.resource_id)
    async with db.begin():
        if await _proof(db, slug, proof) != (merchant, customer):
            raise HTTPException(401, _INVALID_PROOF)
        issued = await db.scalar(
            update(GoogleObject)
            .where(
                GoogleObject.id == target,
                GoogleObject.synced_tag == GoogleObject.update_tag,
            )
            .values(issued_at=func.clock_timestamp())
            .returning(GoogleObject.id)
        )
        if issued is None:
            raise GoogleError("GOOGLE_NEWER_REVISION", retry_after=0)
    return url


def _render_asset(kind: str, raw: bytes | None) -> bytes:
    source = _decode_asset(raw)
    if kind == "logo":
        icon = _default_icon("#172033", "#FFFFFF")
        if source is None or max(source.size) > min(source.size) * 20:
            source = icon
        contained = ImageOps.contain(source, (462, 462), Image.Resampling.LANCZOS)
        rendered = Image.new("RGBA", (660, 660), "#172033")
        rendered.alpha_composite(
            contained, ((660 - contained.width) // 2, (660 - contained.height) // 2)
        )
    else:
        if source is None:
            raise HTTPException(404, "Card image not found.")
        rendered = ImageOps.pad(
            source, (1032, 812), Image.Resampling.LANCZOS, color=(0, 0, 0, 0)
        )
    output = BytesIO()
    rendered.save(output, "PNG")
    return output.getvalue()


async def asset(db: AsyncSession, slug: str, kind: str, version: str) -> bytes:
    if kind == "stamp-art":
        return await _stamp_asset(db, slug, version)
    async with db.begin():
        if kind in {"branch-logo", "branch-strip"}:
            column = (
                BranchCardDesign.logo_path
                if kind == "branch-logo"
                else BranchCardDesign.strip_image_path
            )
            merchant = await db.scalar(
                select(Merchant.id)
                .join(
                    BranchCardDesign,
                    BranchCardDesign.merchant_id == Merchant.id,
                )
                .where(
                    Merchant.slug == slug,
                    column == version,
                    select(GoogleClass.id)
                    .where(
                        GoogleClass.merchant_id == Merchant.id,
                        GoogleClass.branch_id == BranchCardDesign.branch_id,
                    )
                    .exists(),
                )
                .limit(1)
                .with_for_update(read=True, of=Merchant)
            )
            if merchant is None:
                raise HTTPException(404, "Card image not found.")
            key = "logo" if kind == "branch-logo" else "strip"
            raw = await _read_asset(
                BRANCH_LOGOS if key == "logo" else BRANCH_STRIPS, merchant, version
            )
        else:
            key, raw = kind, await _merchant_asset(db, slug, kind, version)
    return await to_thread.run_sync(_render_asset, key, raw, limiter=_asset_slots)


async def _stamp_asset(db: AsyncSession, slug: str, version: str) -> bytes:
    branch, revision, earned = version.split("-")
    async with db.begin():
        row = (
            await db.execute(
                select(Merchant.id, CardDesign, BranchCardDesign)
                .join(Branch, Branch.merchant_id == Merchant.id)
                .join(CardDesign, CardDesign.merchant_id == Merchant.id)
                .outerjoin(
                    BranchCardDesign,
                    (BranchCardDesign.branch_id == Branch.id)
                    & (BranchCardDesign.merchant_id == Merchant.id),
                )
                .where(
                    Merchant.slug == slug,
                    Merchant.is_active,
                    Branch.id == UUID(hex=branch),
                    select(GoogleClass.id)
                    .where(GoogleClass.merchant_id == Merchant.id)
                    .exists(),
                )
                .with_for_update(read=True, of=Merchant)
            )
        ).one_or_none()
        if row is None:
            raise HTTPException(404, "Card image not found.")
        merchant, design, custom = row
        appearance = custom or design
        if revision != _stamp_version(appearance) or int(earned) > _stamp_positions(
            appearance
        ):
            raise HTTPException(404, "Card image not found.")
        raw = await _read_asset(
            BRANCH_STAMPS, merchant, custom.stamp_image_path if custom else None
        )

    def render() -> bytes:
        image = stamp_artwork(
            (1032, 336),
            appearance.background_color,
            custom.stamp_style if custom else None,
            int(earned),
            _decode_asset(raw),
        )
        output = BytesIO()
        image.save(output, "PNG")
        return output.getvalue()

    return await to_thread.run_sync(render, limiter=_asset_slots)


async def _merchant_asset(
    db: AsyncSession, slug: str, kind: str, version: str
) -> bytes | None:
    row = (
        await db.execute(
            select(Merchant.id, Merchant.logo, CardDesign.strip_image_path)
            .join(CardDesign, CardDesign.merchant_id == Merchant.id)
            .where(
                Merchant.slug == slug,
                select(GoogleClass.id)
                .where(GoogleClass.merchant_id == Merchant.id)
                .exists(),
            )
            .with_for_update(read=True, of=Merchant)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Card image not found.")
    merchant, logo, strip = row
    reference = (logo or _DEFAULT_LOGO) if kind == "logo" else strip
    if version != reference:
        raise HTTPException(404, "Card image not found.")
    return await _read_asset(
        "merchant-logos" if kind == "logo" else STRIPS,
        merchant,
        None if reference == _DEFAULT_LOGO else reference,
    )

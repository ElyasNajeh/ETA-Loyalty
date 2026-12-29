import logging
import re
from datetime import datetime, timezone
from ipaddress import ip_address
from typing import Annotated, Literal
from uuid import UUID

from fastapi import (
    APIRouter,
    Body,
    Cookie,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
)
from pydantic import Json
from redis.asyncio import Redis

from app.core.config import settings
from app.core.errors import APIError
from app.core.logging import log_event
from app.core.redis import get_redis, limit_request
from app.db.database import DB
from app.features.audit.service import record
from app.features.auth.cookies import require_trusted_origin
from app.features.auth.dependency import ActiveUser
from app.features.authorization.dependency import (
    MerchantOwner,
    PlatformAdmin,
    merchant_scope,
)
from app.features.authorization.registry import RoleName
from app.features.authorization.staff import lock_owner_merchant, lock_role_session
from app.features.authorization.tenant import lock_merchant
from app.features.customers.proof import PROOF_COOKIE
from app.features.wallet import (
    branch_design,
    branding,
    google_service,
    proximity,
    public,
    service,
)
from app.features.wallet.google import GoogleError
from app.features.wallet.passkit import Credentials
from app.features.wallet.schema import (
    AppleLog,
    BranchDesignChanges,
    BranchDesignResponse,
    CustomerRewards,
    DesignPatch,
    DesignResponse,
    GoogleSaveResponse,
    ImageKey,
    PublicReward,
    PublicProgram,
    PushToken,
    SerialNumbers,
    Slug,
    WalletCapabilities,
    WalletStatus,
)
from app.shared.pagination import Page, PageSize, PaginatedResponse

router = APIRouter(tags=["Wallet"])
protocol = APIRouter(prefix="/apple-wallet/v1", tags=["Apple Wallet Web Service"])
WRITE = [Depends(require_trusted_origin)]
STRIP_FILE = Annotated[
    UploadFile,
    File(description="Single-frame PNG or JPEG up to 4 MiB and 4096 pixels per side"),
]
PASS_RESPONSE = {200: {"content": {service.PASS_MEDIA: {}}}}
IMAGE_RESPONSE = {200: {"content": {"image/png": {}}}}
_REGISTRATIONS = "/devices/{deviceLibraryIdentifier}/registrations/{passTypeIdentifier}"
_DEVICE_ID = re.compile(r"[A-Za-z0-9._~-]{1,128}")
_SERIAL = re.compile(r"[0-9a-f]{32}")
_CURSOR = re.compile(r"[0-9]{1,19}")


def _credentials(request: Request) -> Credentials:
    credentials = request.app.state.wallet_credentials
    if credentials is None:
        raise APIError(404, "PROVIDER_DISABLED", "Apple Wallet is unavailable.")
    return credentials


Signer = Annotated[Credentials, Depends(_credentials)]


def _limit(operation: str, maximum: int):
    async def rate_limit(
        request: Request, redis: Annotated[Redis, Depends(get_redis)]
    ) -> None:
        try:
            ip = str(ip_address(request.client.host)) if request.client else "unknown"
        except ValueError:
            ip = "unknown"
        await limit_request(redis, operation, ip, maximum)

    return Depends(rate_limit)


def _check_pass_type(pass_type: str, serial: str | None = None) -> None:
    if pass_type != settings.APPLE_PASS_TYPE_ID or (
        serial is not None and not _SERIAL.fullmatch(serial)
    ):
        raise HTTPException(401, "Unauthorized.")


def _check_device(library_id: str) -> None:
    if not _DEVICE_ID.fullmatch(library_id):
        raise HTTPException(400, "Invalid device identifier.")


@router.get("/my/merchant/proximity")
async def own_proximity(owner: MerchantOwner, db: DB) -> proximity.ProximityStatus:
    async with db.begin():
        merchant = await lock_owner_merchant(
            db, merchant_scope(owner), owner.claims, operational=False
        )
        return await proximity.coverage(
            db, merchant.id, merchant.is_active, datetime.now(timezone.utc)
        )


@router.get("/merchants/{merchant_id}/proximity")
async def support_proximity(
    merchant_id: UUID, admin: PlatformAdmin, db: DB
) -> proximity.ProximityStatus:
    async with db.begin():
        await lock_role_session(db, admin.claims, RoleName.SUPER_ADMIN)
        merchant = await lock_merchant(
            db, merchant_id, exclusive=False, active_only=False
        )
        result = await proximity.coverage(
            db, merchant.id, merchant.is_active, datetime.now(timezone.utc)
        )
        record(
            db,
            actor_user_id=admin.profile.id,
            merchant_id=merchant.id,
            branch_id=None,
            action="branch.proximity_support_view",
            entity_type="merchant",
            entity_id=merchant.id,
            details={},
        )
        return result


@router.get("/my/merchant/card-design")
async def own_design(owner: MerchantOwner, db: DB) -> DesignResponse:
    return await branding.get_design(db, owner, merchant_scope(owner))


@router.patch("/my/merchant/card-design", dependencies=WRITE)
async def edit_design(
    data: DesignPatch, owner: MerchantOwner, db: DB
) -> DesignResponse:
    return await branding.update_design(db, owner, merchant_scope(owner), data)


@router.get(
    "/my/merchant/card-design/strip-image",
    responses=IMAGE_RESPONSE,
    response_class=Response,
)
async def own_strip(owner: MerchantOwner, db: DB) -> Response:
    return Response(
        await branding.read_strip(db, owner, merchant_scope(owner)),
        media_type="image/png",
    )


@router.get("/my/branches/{branch_id}/card-design")
async def own_branch_design(
    branch_id: UUID, owner: MerchantOwner, db: DB
) -> BranchDesignResponse:
    return await branch_design.read(db, owner, merchant_scope(owner), branch_id)


@router.put("/my/branches/{branch_id}/card-design", dependencies=WRITE)
async def save_branch_design(
    branch_id: UUID,
    owner: MerchantOwner,
    db: DB,
    data: Annotated[
        Json[BranchDesignChanges], Form(description="Card fields encoded as JSON.")
    ],
    logo: Annotated[UploadFile | None, File()] = None,
    strip: Annotated[UploadFile | None, File()] = None,
    stamp: Annotated[UploadFile | None, File()] = None,
) -> BranchDesignResponse:
    """Save the branch design and optional PNG/JPEG replacements in one operation."""
    return await branch_design.save(
        db, owner, merchant_scope(owner), branch_id, data, logo, strip, stamp
    )


@router.get(
    "/my/branches/{branch_id}/card-design/images/{kind}",
    responses=IMAGE_RESPONSE,
    response_class=Response,
)
async def branch_design_image(
    branch_id: UUID,
    kind: Literal["logo", "strip", "stamp"],
    owner: MerchantOwner,
    db: DB,
) -> Response:
    image = await branch_design.asset(db, owner, merchant_scope(owner), branch_id, kind)
    return Response(
        image, media_type="image/png", headers={"Cache-Control": "private, no-store"}
    )


@router.put("/my/merchant/card-design/strip-image", dependencies=WRITE)
async def put_strip(file: STRIP_FILE, owner: MerchantOwner, db: DB) -> DesignResponse:
    return await branding.set_strip(db, owner, merchant_scope(owner), file)


@router.delete(
    "/my/merchant/card-design/strip-image", status_code=204, dependencies=WRITE
)
async def remove_strip(owner: MerchantOwner, db: DB) -> Response:
    await branding.set_strip(db, owner, merchant_scope(owner), None)
    return Response(status_code=204)


@router.get("/merchants/{merchant_id}/card-design")
async def support_design(
    merchant_id: UUID, admin: PlatformAdmin, db: DB
) -> DesignResponse:
    return await branding.get_design(db, admin, merchant_id)


@router.get(
    "/merchants/{merchant_id}/card-design/strip-image",
    responses=IMAGE_RESPONSE,
    response_class=Response,
)
async def support_strip(merchant_id: UUID, admin: PlatformAdmin, db: DB) -> Response:
    return Response(
        await branding.read_strip(db, admin, merchant_id), media_type="image/png"
    )


@router.get("/my/customers/{customer_id}/wallet")
async def own_wallet_status(
    customer_id: UUID, actor: ActiveUser, db: DB
) -> WalletStatus:
    return await branding.wallet_status(db, actor, customer_id)


@router.get("/merchants/{merchant_id}/customers/{customer_id}/wallet")
async def support_wallet_status(
    merchant_id: UUID, customer_id: UUID, admin: PlatformAdmin, db: DB
) -> WalletStatus:
    return await branding.wallet_status(db, admin, customer_id, merchant_id=merchant_id)


@router.post(
    "/public/customers/apple-wallet/{slug}",
    dependencies=[_limit("wallet_issue", 20), *WRITE],
    responses=PASS_RESPONSE,
    response_class=Response,
)
async def issue_pass(
    slug: Slug, request: Request, credentials: Signer, db: DB
) -> Response:
    """Issue or re-download a pass using the enrollment or recovery proof cookie."""
    return await service.issue(
        db, credentials, slug, request.cookies.get(PROOF_COOKIE, "")
    )


@router.get(
    "/public/wallet/capabilities", dependencies=[_limit("wallet_capabilities", 120)]
)
async def capabilities() -> WalletCapabilities:
    return WalletCapabilities(
        apple_available=settings.APPLE_WALLET_ENABLED,
        google_available=settings.GOOGLE_WALLET_ENABLED,
    )


@router.post(
    "/public/customers/google-wallet/{slug}",
    dependencies=[_limit("google_wallet_issue", 12), *WRITE],
    responses={
        401: {"description": "Customer proof unavailable"},
        404: {"description": "Google Wallet disabled"},
        409: {"description": "Merchant class review pending or rejected"},
        503: {"description": "Google Wallet could not complete provisioning"},
    },
)
async def issue_google(
    slug: Slug,
    request: Request,
    db: DB,
    redis: Annotated[Redis, Depends(get_redis)],
    payload: Annotated[None, Body()] = None,
) -> GoogleSaveResponse:
    """Create a sensitive save URL for the customer identified by the proof cookie."""
    client = request.app.state.google_wallet
    if client is None:
        log_event(
            logging.INFO,
            "google_wallet_issuance_unavailable",
            reason="GOOGLE_PROVIDER_DISABLED",
            stage="configuration",
        )
        raise APIError(404, "PROVIDER_DISABLED", "Google Wallet is unavailable.")
    try:
        return GoogleSaveResponse(
            save_url=await google_service.issue(
                db, client, redis, slug, request.cookies.get(PROOF_COOKIE, "")
            )
        )
    except GoogleError as exc:
        log_event(
            logging.WARNING,
            "google_wallet_issuance_unavailable",
            reason=exc.code,
            provider_status=exc.status or None,
            stage=exc.stage,
            **(
                {"differing_fields": exc.differing_fields}
                if exc.differing_fields
                else {}
            ),
        )
        if exc.code in {"GOOGLE_CLASS_REVIEW_REQUIRED", "GOOGLE_CLASS_REJECTED"}:
            raise HTTPException(
                409,
                {
                    "code": exc.code,
                    "message": "The merchant’s Google Wallet card is not currently available.",
                },
            ) from None
        headers = (
            {"Retry-After": str(max(1, int(exc.retry_after)))}
            if exc.retry_after is not None
            else None
        )
        raise HTTPException(
            503,
            {
                "code": "GOOGLE_WALLET_UNAVAILABLE",
                "message": "Google Wallet could not complete this request.",
            },
            headers=headers,
        ) from None


@router.get(
    google_service.ASSET_PATH,
    dependencies=[_limit("google_wallet_asset", 300)],
    responses=IMAGE_RESPONSE,
    response_class=Response,
)
async def google_asset(
    slug: Slug,
    kind: Literal["logo", "strip", "branch-logo", "branch-strip", "stamp-art"],
    version: str,
    db: DB,
) -> Response:
    pattern = (
        r"[a-f0-9]{32}-[a-f0-9]{16}-(?:[0-9]|1[0-2])"
        if kind == "stamp-art"
        else r"(?:default-v1|[a-f0-9]{32}[.]png)"
    )
    if not settings.GOOGLE_WALLET_ENABLED or not re.fullmatch(pattern, version):
        raise HTTPException(404, "Card image not found.")
    return Response(
        await google_service.asset(db, slug, kind, version), media_type="image/png"
    )


@router.get(
    "/public/merchants/{slug}/program", dependencies=[_limit("public_program", 120)]
)
async def public_program(
    slug: Slug, db: DB, page: Page = 1, page_size: PageSize = 20
) -> PublicProgram:
    return await public.program_information(db, slug, page, page_size)


@router.get(
    "/public/merchants/{slug}/program/logo",
    dependencies=[_limit("public_program_logo", 240)],
    responses=IMAGE_RESPONSE,
    response_class=Response,
)
async def public_program_logo(slug: Slug, db: DB) -> Response:
    return Response(await public.program_logo(db, slug), media_type="image/png")


@router.get(
    "/public/merchants/{slug}/rewards", dependencies=[_limit("public_rewards", 120)]
)
async def public_rewards(
    slug: Slug, db: DB, page: Page = 1, page_size: PageSize = 20
) -> PaginatedResponse[PublicReward]:
    return await public.rewards(db, slug, page, page_size)


@router.get(
    "/public/customers/wallet-session/rewards",
    dependencies=[_limit("private_rewards", 60)],
)
async def private_rewards(
    db: DB,
    response: Response,
    proof: Annotated[str, Cookie(alias=PROOF_COOKIE)] = "",
    page: Page = 1,
    page_size: PageSize = 20,
) -> CustomerRewards:
    response.headers["Cache-Control"] = "private, no-store"
    return await public.customer_rewards(db, proof, page, page_size)


@router.get(
    "/public/customers/wallet-session/design/{kind}",
    dependencies=[_limit("private_card_image", 120)],
    responses=IMAGE_RESPONSE,
    response_class=Response,
)
async def private_card_image(
    kind: Literal["logo", "strip", "stamp"],
    db: DB,
    proof: Annotated[str, Cookie(alias=PROOF_COOKIE)] = "",
) -> Response:
    image = await public.customer_design_image(db, proof, kind)
    return Response(
        image, media_type="image/png", headers={"Cache-Control": "private, no-store"}
    )


@router.get(
    "/public/merchants/{slug}/rewards/images/{image_key}",
    dependencies=[_limit("public_reward_image", 240)],
    responses=IMAGE_RESPONSE,
    response_class=Response,
)
async def public_reward_image(slug: Slug, image_key: ImageKey, db: DB) -> Response:
    return Response(
        await public.reward_image(db, slug, image_key), media_type="image/png"
    )


@protocol.post(
    _REGISTRATIONS + "/{serialNumber}",
    dependencies=[_limit("wallet_register", 300)],
    response_class=Response,
    responses={
        201: {"description": "Registered"},
        401: {"description": "Unauthorized"},
    },
)
async def register_device(
    deviceLibraryIdentifier: str,
    passTypeIdentifier: str,
    serialNumber: str,
    payload: PushToken,
    request: Request,
    credentials: Signer,
    db: DB,
) -> Response:
    _check_pass_type(passTypeIdentifier, serialNumber)
    _check_device(deviceLibraryIdentifier)
    created = await service.register_device(
        db,
        credentials,
        serialNumber,
        request.headers.get("Authorization", ""),
        deviceLibraryIdentifier,
        payload.pushToken,
    )
    return Response(status_code=201 if created else 200)


@protocol.delete(
    _REGISTRATIONS + "/{serialNumber}",
    dependencies=[_limit("wallet_unregister", 300)],
    response_class=Response,
    responses={401: {"description": "Unauthorized"}},
)
async def unregister_device(
    deviceLibraryIdentifier: str,
    passTypeIdentifier: str,
    serialNumber: str,
    request: Request,
    credentials: Signer,
    db: DB,
) -> Response:
    _check_pass_type(passTypeIdentifier, serialNumber)
    _check_device(deviceLibraryIdentifier)
    await service.unregister_device(
        db,
        credentials,
        serialNumber,
        request.headers.get("Authorization", ""),
        deviceLibraryIdentifier,
    )
    return Response(status_code=200)


@protocol.get(
    _REGISTRATIONS,
    dependencies=[Depends(_credentials), _limit("wallet_list_updates", 600)],
    response_model=SerialNumbers,
    responses={204: {"description": "No updated passes"}},
)
async def list_updates(
    deviceLibraryIdentifier: str,
    passTypeIdentifier: str,
    db: DB,
    passesUpdatedSince: str | None = None,
) -> SerialNumbers | Response:
    _check_pass_type(passTypeIdentifier)
    _check_device(deviceLibraryIdentifier)
    since = 0
    if passesUpdatedSince is not None:
        if (
            not _CURSOR.fullmatch(passesUpdatedSince)
            or int(passesUpdatedSince) > 9_223_372_036_854_775_807
        ):
            raise HTTPException(400, "Invalid update cursor.")
        since = int(passesUpdatedSince)
    changes = await service.updated_passes(db, deviceLibraryIdentifier, since)
    if changes is None:
        return Response(status_code=204)
    serials, latest = changes
    return SerialNumbers(serialNumbers=serials, lastUpdated=str(latest))


@protocol.get(
    "/passes/{passTypeIdentifier}/{serialNumber}",
    dependencies=[_limit("wallet_download", 600)],
    response_class=Response,
    responses={
        **PASS_RESPONSE,
        304: {"description": "Not modified"},
        401: {"description": "Unauthorized"},
    },
)
async def download_pass(
    passTypeIdentifier: str,
    serialNumber: str,
    request: Request,
    credentials: Signer,
    db: DB,
) -> Response:
    _check_pass_type(passTypeIdentifier, serialNumber)
    return await service.download(
        db,
        credentials,
        serialNumber,
        request.headers.get("Authorization", ""),
        request.headers.get("If-Modified-Since", ""),
    )


@protocol.post(
    "/log",
    dependencies=[Depends(_credentials), _limit("wallet_client_log", 30)],
    response_class=Response,
)
async def apple_log(payload: AppleLog) -> Response:
    # Apple client messages can contain any credential or customer field.
    log_event(logging.INFO, "wallet_client_logs_received", count=len(payload.logs))
    return Response(status_code=200)

from typing import Annotated
from uuid import UUID

from anyio import to_thread
from fastapi import APIRouter, Body, Cookie, Depends, HTTPException, Query, Response
from redis.asyncio import Redis
from sqlalchemy import select

from app.core.redis import get_redis, limit_request
from app.db.database import DB
from app.features.auth.cookies import require_trusted_origin
from app.features.auth.dependency import ActiveUser, UserSession
from app.features.authorization.dependency import require_roles
from app.features.authorization.registry import (
    CUSTOMERS_VIEW,
    LOYALTY_EARN,
    LOYALTY_TRANSACTIONS_VIEW,
    REWARDS_REDEEM,
    RoleName,
)
from app.features.authorization.staff import staff_scope
from app.features.customers import consent, enrollment, recovery, service
from app.features.customers.model import Customer
from app.features.customers.proof import (
    PROOF_COOKIE,
    set_customer_proof,
    wallet_profile,
)
from app.features.customers.rate_limit import public_limit
from app.features.customers.schema import (
    CustomerCardAppearance,
    CustomerCount,
    CustomerDetail,
    CustomerFilters,
    CustomerListRow,
    CustomerPatch,
    CustomerProximity,
    CustomerProximityUpdate,
    CustomerResponse,
    CustomerWalletSession,
    EnrollmentAccepted,
    EnrollmentInput,
    EnrollmentPage,
    ManualRegistration,
    RecoveryConsume,
    RecoveryIssue,
    RecoveryLink,
    RegistrationCode,
    RegistrationLink,
    SupportCustomerDetail,
)
from app.features.loyalty.model import LoyaltySettings
from app.features.rewards.value import customer_voucher
from app.features.users.schema import UserStatus
from app.features.wallet.branch_design import effective_design
from app.shared.pagination import Page, PageSize, PaginatedResponse

_STAFF = require_roles(RoleName.MERCHANT_OWNER, RoleName.EMPLOYEE)
_PLATFORM = require_roles(RoleName.SUPER_ADMIN)
SupportAdmin = Annotated[UserSession, Depends(_PLATFORM)]
WRITE = [Depends(require_trusted_origin)]

staff_router = APIRouter(
    prefix="/my/customers", tags=["Customers"], dependencies=[Depends(_STAFF)]
)
support_router = APIRouter(
    prefix="/merchants/{merchant_id}/customers", tags=["Customer Support"]
)
public_router = APIRouter(prefix="/public/customers", tags=["Public Enrollment"])
registration_router = APIRouter(
    prefix="/my/branches/{branch_id}/registration",
    tags=["Customer Registration"],
    dependencies=[Depends(_STAFF)],
)


@staff_router.get("")
async def list_customers(
    filters: Annotated[CustomerFilters, Query()],
    actor: ActiveUser,
    db: DB,
) -> PaginatedResponse[CustomerListRow]:
    staff = staff_scope(actor, CUSTOMERS_VIEW)
    return await service.list_customers(
        db,
        staff.merchant_id,
        filters,
        balance_branch_id=staff.branch_id,
        allow_balance_sort=actor.profile.role == RoleName.MERCHANT_OWNER,
    )


@staff_router.get("/{customer_id}")
async def get_customer(
    customer_id: UUID,
    actor: ActiveUser,
    db: DB,
    history_page: Page = 1,
    history_page_size: PageSize = 20,
    redemption_branch_id: UUID | None = None,
    redemption_page: Page = 1,
    redemption_page_size: PageSize = 20,
    include_history: bool = True,
    include_proximity: bool = False,
) -> CustomerDetail:
    staff = staff_scope(actor, CUSTOMERS_VIEW)
    owner = actor.profile.role == RoleName.MERCHANT_OWNER
    return await service.customer_detail(
        db,
        staff.merchant_id,
        customer_id,
        branch_id=staff.branch_id,
        page=history_page,
        page_size=history_page_size,
        include_loyalty=owner or LOYALTY_TRANSACTIONS_VIEW in actor.profile.permissions,
        reveal_code=owner
        or bool({LOYALTY_EARN, REWARDS_REDEEM}.intersection(actor.profile.permissions)),
        redemption_branch_id=redemption_branch_id,
        redemption_page=redemption_page,
        redemption_page_size=redemption_page_size,
        include_history=include_history,
        include_balance=True,
        include_proximity=include_proximity,
    )


@staff_router.post("", status_code=201, dependencies=WRITE)
async def register_customer(
    data: ManualRegistration, actor: ActiveUser, db: DB
) -> CustomerResponse:
    return await service.manual_registration(db, actor, data)


@staff_router.patch("/{customer_id}", dependencies=WRITE)
async def patch_customer(
    customer_id: UUID, data: CustomerPatch, actor: ActiveUser, db: DB
) -> CustomerResponse:
    return await service.update_customer(db, actor, customer_id, data)


@staff_router.put("/{customer_id}/proximity", dependencies=WRITE)
async def set_customer_proximity(
    customer_id: UUID,
    data: CustomerProximityUpdate,
    actor: ActiveUser,
    db: DB,
    redis: Annotated[Redis, Depends(get_redis)],
) -> CustomerProximity:
    await limit_request(redis, "customer-proximity", str(actor.profile.id), 30)
    return await service.change_proximity(db, actor, customer_id, data)


@staff_router.put("/{customer_id}/status", dependencies=WRITE)
async def set_customer_status(
    customer_id: UUID, data: UserStatus, actor: ActiveUser, db: DB
) -> CustomerResponse:
    return await service.change_status(db, actor, customer_id, data.is_active)


@staff_router.post("/{customer_id}/recovery-links", status_code=201, dependencies=WRITE)
async def issue_recovery_link(
    customer_id: UUID,
    data: RecoveryIssue,
    actor: ActiveUser,
    db: DB,
    response: Response,
) -> RecoveryLink:
    """Issue a one-time link after the merchant has verified the customer's identity."""
    response.headers["Cache-Control"] = "private, no-store"
    return await recovery.issue_recovery_link(db, actor, customer_id)


@support_router.get("")
async def support_list(
    merchant_id: UUID,
    filters: Annotated[CustomerFilters, Query()],
    admin: SupportAdmin,
    db: DB,
) -> PaginatedResponse[CustomerListRow]:
    return await service.support_list(db, admin, merchant_id, filters)


@support_router.get("/count")
async def support_count(
    merchant_id: UUID,
    db: DB,
    admin: SupportAdmin,
    registration_branch_id: UUID | None = None,
) -> CustomerCount:
    return await service.support_count(db, admin, merchant_id, registration_branch_id)


@support_router.get("/{customer_id}")
async def support_detail(
    merchant_id: UUID,
    customer_id: UUID,
    admin: SupportAdmin,
    db: DB,
    history_page: Page = 1,
    history_page_size: PageSize = 20,
    redemption_branch_id: UUID | None = None,
    redemption_page: Page = 1,
    redemption_page_size: PageSize = 20,
) -> SupportCustomerDetail:
    return await service.customer_detail(
        db,
        merchant_id,
        customer_id,
        include_loyalty=True,
        support_actor_id=admin.profile.id,
        page=history_page,
        page_size=history_page_size,
        redemption_branch_id=redemption_branch_id,
        redemption_page=redemption_page,
        redemption_page_size=redemption_page_size,
    )


@registration_router.get("")
async def registration_link(
    branch_id: UUID, actor: ActiveUser, db: DB
) -> RegistrationLink:
    return await enrollment.registration_link(db, actor, branch_id)


@public_router.get(
    "/enroll/{code}", dependencies=[Depends(public_limit("enrollment_page"))]
)
async def enrollment_info(code: RegistrationCode, db: DB) -> EnrollmentPage:
    return await enrollment.enrollment_page(db, code)


@public_router.get(
    "/enroll/{code}/logo",
    dependencies=[Depends(public_limit("enrollment_logo"))],
    responses={200: {"content": {"image/png": {}}}},
    response_class=Response,
)
async def enrollment_logo(code: RegistrationCode, db: DB) -> Response:
    return Response(
        await enrollment.enrollment_logo(db, code),
        media_type="image/png",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@public_router.post(
    "/enroll/{code}",
    status_code=202,
    dependencies=[Depends(public_limit("enrollment_submit")), *WRITE],
)
async def submit_enrollment(
    code: RegistrationCode,
    data: EnrollmentInput,
    response: Response,
    db: DB,
    redis: Annotated[Redis, Depends(get_redis)],
) -> EnrollmentAccepted:
    """Accept a registration without disclosing whether the phone is already enrolled."""
    customer, version = await enrollment.enroll(db, redis, code, data)
    set_customer_proof(response, customer, version)
    return EnrollmentAccepted()


@public_router.post(
    "/recovery/consume",
    status_code=204,
    dependencies=[Depends(public_limit("recovery_consume")), *WRITE],
)
async def consume_recovery(data: RecoveryConsume, db: DB) -> Response:
    customer, version = await recovery.consume_recovery_link(
        db, data.token.get_secret_value()
    )
    response = Response(status_code=204)
    set_customer_proof(response, customer, version)
    return response


@public_router.get(
    "/wallet-session", dependencies=[Depends(public_limit("wallet_session"))]
)
async def customer_wallet_session(
    db: DB, response: Response, proof: Annotated[str, Cookie(alias=PROOF_COOKIE)] = ""
) -> CustomerWalletSession:
    result = await wallet_profile(db, proof)
    if result is None:
        raise HTTPException(401, "A valid customer proof is required.")
    merchant, customer, promotional_consent = result
    response.headers["Cache-Control"] = "private, no-store"
    async with db.begin():
        program_type, balance, voucher = (
            await db.execute(
                select(
                    LoyaltySettings.program_type,
                    Customer.points_balance,
                    customer_voucher(),
                )
                .join(Customer, Customer.merchant_id == LoyaltySettings.merchant_id)
                .where(Customer.id == customer.id, Customer.merchant_id == merchant.id)
            )
        ).one()
        default, custom = await effective_design(
            db, merchant.id, customer.registration_branch_id
        )
        design = custom or default
        appearance = CustomerCardAppearance(
            stamp_style=custom.stamp_style if custom else None,
            has_stamp_image=bool(custom and custom.stamp_image_path),
            title=design.card_title,
            title_ar=design.card_title_ar,
            title_en=design.card_title_en,
            background_color=design.background_color,
            foreground_color=design.foreground_color,
            has_logo=bool((custom.logo_path if custom else None) or merchant.logo),
            has_strip=bool(
                (custom.strip_image_path if custom else None)
                or default.strip_image_path
            ),
        )
    return CustomerWalletSession(
        merchant_slug=merchant.slug,
        merchant_name=merchant.name,
        merchant_name_ar=merchant.name_ar,
        merchant_name_en=merchant.name_en,
        program_type=program_type,
        points=str(balance),
        voucher_balance=voucher,
        loyalty_code=customer.loyalty_code,
        qr_code_data_uri=await to_thread.run_sync(
            enrollment.qr_data_uri, customer.loyalty_code
        ),
        promotional_consent=promotional_consent,
        appearance=appearance,
    )


@public_router.delete(
    "/wallet-session/promotional-consent",
    status_code=204,
    dependencies=[Depends(public_limit("marketing_withdrawal")), *WRITE],
)
async def withdraw_marketing_consent(
    db: DB,
    redis: Annotated[Redis, Depends(get_redis)],
    proof: Annotated[str, Cookie(alias=PROOF_COOKIE)] = "",
    payload: Annotated[None, Body()] = None,
) -> Response:
    """Withdraw this customer's consent for the merchant identified by the wallet proof."""
    await consent.withdraw(db, redis, proof)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})

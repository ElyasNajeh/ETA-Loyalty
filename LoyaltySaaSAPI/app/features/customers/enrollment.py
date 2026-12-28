from base64 import b64encode
from io import BytesIO
from uuid import UUID

import qrcode
from anyio import to_thread
from fastapi import HTTPException
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.engine import Row
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.redis import limit_request
from app.features.auth.dependency import UserSession
from app.features.authorization.registry import CUSTOMERS_CREATE
from app.features.authorization.tenant import lock_active_scope
from app.features.branches.model import Branch
from app.features.authorization.staff import staff_scope
from app.features.customers.model import Customer, CustomerMarketingConsent
from app.features.customers.schema import (
    EnrollmentInput,
    EnrollmentPage,
    RegistrationLink,
)
from app.features.customers.service import register
from app.features.loyalty.model import LoyaltySettings, ProgramType
from app.features.merchants.logos import read_merchant_logo_asset
from app.features.merchants.model import Merchant
from app.features.subscriptions.access import require_coverage


async def _enrollment_branch(db: AsyncSession, code: str) -> Row:
    row = (
        await db.execute(
            select(
                Branch.id,
                Branch.merchant_id,
                Branch.name.label("branch_name"),
                Merchant.name.label("merchant_name"),
                Branch.name_ar.label("branch_name_ar"),
                Branch.name_en.label("branch_name_en"),
                Merchant.name_ar.label("merchant_name_ar"),
                Merchant.name_en.label("merchant_name_en"),
                Merchant.logo.is_not(None).label("has_merchant_logo"),
                LoyaltySettings.program_type,
            )
            .join(Merchant, Merchant.id == Branch.merchant_id)
            .outerjoin(LoyaltySettings, LoyaltySettings.merchant_id == Merchant.id)
            .where(
                Branch.registration_code == code,
                Branch.is_active.is_(True),
                Merchant.is_active.is_(True),
            )
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Enrollment link not available.")
    return row


async def enrollment_page(db: AsyncSession, code: str) -> EnrollmentPage:
    branch = await _enrollment_branch(db, code)
    await require_coverage(db, branch.merchant_id, branch.id)
    return EnrollmentPage(
        merchant_name=branch.merchant_name,
        merchant_name_ar=branch.merchant_name_ar,
        merchant_name_en=branch.merchant_name_en,
        branch_name=branch.branch_name,
        branch_name_ar=branch.branch_name_ar,
        branch_name_en=branch.branch_name_en,
        has_merchant_logo=branch.has_merchant_logo,
        program_type=branch.program_type or ProgramType.POINTS,
    )


async def enrollment_logo(db: AsyncSession, code: str) -> bytes:
    async with db.begin():
        branch = await _enrollment_branch(db, code)
        if not await lock_active_scope(db, branch.merchant_id, branch.id):
            raise HTTPException(404, "Enrollment link not available.")
        await require_coverage(db, branch.merchant_id, branch.id)
        reference = await db.scalar(
            select(Merchant.logo).where(Merchant.id == branch.merchant_id)
        )
        return await read_merchant_logo_asset(branch.merchant_id, reference)


async def enroll(
    db: AsyncSession, redis: Redis, code: str, data: EnrollmentInput
) -> tuple[Customer | None, int]:
    async with db.begin():
        branch = await _enrollment_branch(db, code)
        await limit_request(
            redis,
            "enrollment_phone",
            f"{branch.merchant_id}:{data.phone}",
            5,
            window_seconds=300,
        )
        if not await lock_active_scope(db, branch.merchant_id, branch.id):
            raise HTTPException(404, "Enrollment link not available.")
        await require_coverage(db, branch.merchant_id, branch.id)
        version = await db.scalar(
            select(Merchant.customer_proof_version).where(
                Merchant.id == branch.merchant_id
            )
        )
        assert version is not None
        customer = await register(db, branch.merchant_id, branch.id, data)
        if customer is not None:
            db.add(
                CustomerMarketingConsent(
                    merchant_id=customer.merchant_id,
                    customer_id=customer.id,
                    granted=data.promotional_consent,
                    terms_version=data.consent_version,
                    language=data.consent_language,
                )
            )
        return customer, version


def qr_data_uri(value: str) -> str:
    output = BytesIO()
    qrcode.make(value).save(output, format="PNG")
    return "data:image/png;base64," + b64encode(output.getvalue()).decode("ascii")


async def registration_link(
    db: AsyncSession, actor: UserSession, branch_id: UUID
) -> RegistrationLink:
    scope = staff_scope(actor, CUSTOMERS_CREATE)
    if scope.branch_id is not None and scope.branch_id != branch_id:
        raise HTTPException(404, "Branch not found.")
    async with db.begin():
        code = await db.scalar(
            select(Branch.registration_code).where(
                Branch.id == branch_id,
                Branch.merchant_id == scope.merchant_id,
            )
        )
    if code is None:
        raise HTTPException(404, "Branch not found.")
    url = f"{settings.PUBLIC_BASE_URL.rstrip('/')}/enroll/{code}"
    return RegistrationLink(
        url=url, qr_code_data_uri=await to_thread.run_sync(qr_data_uri, url)
    )

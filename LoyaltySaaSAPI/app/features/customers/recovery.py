from datetime import datetime, timedelta, timezone
from secrets import token_urlsafe
from uuid import UUID

from anyio import to_thread
from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import hash_token
from app.features.auth.dependency import UserSession
from app.features.authorization.registry import CUSTOMERS_RECOVER
from app.features.authorization.staff import lock_staff_scope
from app.features.authorization.tenant import lock_active_scope
from app.features.customers.enrollment import qr_data_uri
from app.features.customers.model import Customer, CustomerRecoveryToken
from app.features.customers.schema import RecoveryLink
from app.features.customers.service import (
    audit_customer,
    revoke_recovery_tokens,
    scoped_customer,
)
from app.features.merchants.model import Merchant
from app.features.subscriptions.access import require_coverage


async def issue_recovery_link(
    db: AsyncSession, actor: UserSession, customer_id: UUID
) -> RecoveryLink:
    async with db.begin():
        staff = await lock_staff_scope(db, actor, CUSTOMERS_RECOVER)
        customer = await scoped_customer(
            db, staff.merchant_id, customer_id, lock=True, active_only=True
        )
        await revoke_recovery_tokens(db, customer, staff, reason="link_replaced")
        token = token_urlsafe(32)
        expires_at = datetime.now(timezone.utc) + timedelta(
            seconds=settings.CUSTOMER_RECOVERY_TTL_SECONDS
        )
        db.add(
            CustomerRecoveryToken(
                customer_id=customer.id,
                issued_by=staff.user_id,
                token_hash=hash_token(token),
                expires_at=expires_at,
            )
        )
        audit_customer(db, customer, "recovery_issued", staff)
    # The browser fragment is excluded from the page's HTTP request. Clients POST the
    # secret in the body of the consumption endpoint, never in a URL path or query.
    url = f"{settings.PUBLIC_BASE_URL.rstrip('/')}/recover#token={token}"
    return RecoveryLink(
        recovery_url=url,
        qr_code_data_uri=await to_thread.run_sync(qr_data_uri, url),
        expires_at=expires_at,
    )


async def consume_recovery_link(db: AsyncSession, token: str) -> tuple[Customer, int]:
    invalid = HTTPException(401, "The recovery link is invalid or no longer available.")
    digest = hash_token(token)
    async with db.begin():
        candidate = (
            await db.execute(
                select(
                    CustomerRecoveryToken.customer_id,
                    Customer.merchant_id,
                    Customer.registration_branch_id,
                )
                .join(Customer, Customer.id == CustomerRecoveryToken.customer_id)
                .where(
                    CustomerRecoveryToken.token_hash == digest,
                    CustomerRecoveryToken.used_at.is_(None),
                    CustomerRecoveryToken.revoked_at.is_(None),
                    CustomerRecoveryToken.expires_at > func.clock_timestamp(),
                )
            )
        ).one_or_none()
        if candidate is None or not await lock_active_scope(
            db, candidate.merchant_id, candidate.registration_branch_id
        ):
            raise invalid
        try:
            customer = await scoped_customer(
                db,
                candidate.merchant_id,
                candidate.customer_id,
                lock=True,
                active_only=True,
            )
        except HTTPException:
            raise invalid from None
        await require_coverage(
            db, candidate.merchant_id, candidate.registration_branch_id
        )

        consumed = await db.scalar(
            update(CustomerRecoveryToken)
            .where(
                CustomerRecoveryToken.customer_id == customer.id,
                CustomerRecoveryToken.token_hash == digest,
                CustomerRecoveryToken.used_at.is_(None),
                CustomerRecoveryToken.revoked_at.is_(None),
                CustomerRecoveryToken.expires_at > func.statement_timestamp(),
            )
            .values(used_at=func.statement_timestamp())
            .returning(CustomerRecoveryToken.issued_by)
        )
        if consumed is None:
            raise invalid
        audit_customer(db, customer, "recovery_consumed", None, issued_by=str(consumed))
        version = await db.scalar(
            select(Merchant.customer_proof_version).where(
                Merchant.id == customer.merchant_id
            )
        )
        assert version is not None
    return customer, version

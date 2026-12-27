from base64 import urlsafe_b64encode
from secrets import token_bytes
from struct import pack, unpack
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Response
from sqlalchemy import ColumnElement, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import API_V1_PREFIX, settings
from app.core.security import scoped_digest
from app.features.customers.model import Customer, CustomerMarketingConsent
from app.features.merchants.model import Merchant
from app.features.subscriptions.access import coverage_query, require_coverage
from app.features.branches.model import Branch

PROOF_COOKIE = "customer_proof"
PROOF_PATH = f"{API_V1_PREFIX}/public/customers"


def _cipher() -> Fernet:
    return Fernet(
        urlsafe_b64encode(scoped_digest("loyalty/customer-proof-key/v1", b""))
    )


def _version(customer: Customer) -> int:
    return int(customer.updated_at.timestamp() * 1_000_000)


def set_customer_proof(
    response: Response, customer: Customer | None, merchant_version: int
) -> None:
    if customer is None:
        # Duplicate and fresh registration responses have the same visible shape.
        plaintext = b"\0" + token_bytes(48)
    else:
        plaintext = (
            b"\2"
            + customer.merchant_id.bytes
            + customer.id.bytes
            + pack("!qq", _version(customer), merchant_version)
        )
    proof = _cipher().encrypt(plaintext).decode("ascii")
    response.set_cookie(
        PROOF_COOKIE,
        proof,
        path=PROOF_PATH,
        max_age=settings.CUSTOMER_RECOVERY_TTL_SECONDS,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
    )


def _decode(proof: str) -> bytes:
    if not proof or len(proof) > 256:
        return b""
    try:
        return _cipher().decrypt(
            proof.encode(), ttl=settings.CUSTOMER_RECOVERY_TTL_SECONDS
        )
    except InvalidToken:
        return b""


def has_promotional_consent(
    merchant_id: UUID | ColumnElement[UUID], customer_id: UUID | ColumnElement[UUID]
) -> ColumnElement[bool]:
    return exists().where(
        CustomerMarketingConsent.merchant_id == merchant_id,
        CustomerMarketingConsent.customer_id == customer_id,
        CustomerMarketingConsent.granted,
        CustomerMarketingConsent.withdrawn_at.is_(None),
    )


async def wallet_profile(
    db: AsyncSession, proof: str, *, require_subscription: bool = True
) -> tuple[Merchant, Customer, bool] | None:
    plaintext = _decode(proof)
    if not plaintext or (len(plaintext), plaintext[0]) not in ((41, 1), (49, 2)):
        return None
    merchant_id = UUID(bytes=plaintext[1:17])
    async with db.begin():
        customer = await _verified_customer(
            db,
            plaintext,
            merchant_id,
            lock=True,
            require_subscription=require_subscription,
        )
        if customer is None:
            return None
        merchant, consent = (
            await db.execute(
                select(
                    Merchant, has_promotional_consent(merchant_id, customer.id)
                ).where(Merchant.id == merchant_id)
            )
        ).one()
        return merchant, customer, bool(consent)


async def resolve_customer_proof(
    db: AsyncSession,
    proof: str,
    merchant_id: UUID,
    *,
    lock: bool = False,
    require_subscription: bool = True,
) -> UUID | None:
    customer = await _verified_customer(
        db,
        _decode(proof),
        merchant_id,
        lock=lock,
        require_subscription=require_subscription,
    )
    return customer.id if customer is not None else None


async def _verified_customer(
    db: AsyncSession,
    plaintext: bytes,
    merchant_id: UUID,
    *,
    lock: bool,
    require_subscription: bool,
) -> Customer | None:
    if not plaintext or plaintext[1:17] != merchant_id.bytes:
        return None
    if len(plaintext) == 49 and plaintext[0] == 2:
        customer_version, merchant_version = unpack("!qq", plaintext[33:])
    elif len(plaintext) == 41 and plaintext[0] == 1:
        customer_version, merchant_version = unpack("!q", plaintext[33:])[0], 0
    else:
        return None
    # Lock in the same order as enrollment/recovery, so deactivation and identity
    # changes cannot commit between proof validation and pass creation.
    merchant_query = select(Merchant.customer_proof_version).where(
        Merchant.id == merchant_id, Merchant.is_active
    )
    if lock:
        merchant_query = merchant_query.with_for_update(read=True)
    if await db.scalar(merchant_query) != merchant_version:
        return None
    subscribed = coverage_query(
        merchant_id, Customer.registration_branch_id, instant=func.clock_timestamp()
    ).exists()
    customer_query = select(Customer, subscribed).where(
        Customer.id == UUID(bytes=plaintext[17:33]),
        Customer.merchant_id == merchant_id,
        Customer.is_active,
        select(Branch.id)
        .where(Branch.id == Customer.registration_branch_id, Branch.is_active)
        .exists(),
    )
    if lock:
        customer_query = customer_query.with_for_update(read=True)
    row = (await db.execute(customer_query)).one_or_none()
    if row is None or _version(row[0]) != customer_version:
        return None
    customer, active_subscription = row
    if require_subscription and not active_subscription:
        await require_coverage(db, merchant_id, customer.registration_branch_id)
    return customer

from hashlib import sha256
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import APIError
from app.features.audit.service import record
from app.features.auth.dependency import UserSession
from app.features.authorization.registry import LOYALTY_EARN, LOYALTY_REVERSE, RoleName
from app.features.authorization.staff import (
    StaffScope,
    lock_staff_scope,
    require_locked_operation_access,
)
from app.features.branches.service import branch_for_merchant
from app.features.customers.model import Customer
from app.features.customers.phone import normalize_phone
from app.features.customers.service import scoped_customer
from app.features.loyalty import history
from app.features.loyalty.balances import (
    branch_balances,
    show_allocations,
    transaction_allocations,
)
from app.features.loyalty.calculation import calculate_points, resolve_purchase
from app.features.loyalty.model import (
    CustomerBranchBalance,
    LoyaltySettings,
    LoyaltyTransaction,
    LoyaltyTransactionAllocation,
    TransactionType,
)
from app.features.loyalty.schema import (
    MAX_BALANCE,
    MAX_RULE_POINTS,
    CustomerIdentity,
    EarnInput,
    PreviewInput,
    PreviewResponse,
    ProgramSwitch,
    PurchasedProduct,
    ReversalInput,
    SettingsPatch,
    SettingsResponse,
    SettingsSnapshot,
    TransactionResponse,
)
from app.features.marketing import reward_alerts
from app.features.rewards.value import customer_voucher
from app.features.subscriptions.access import require_coverage
from app.shared import crud


async def get_settings(
    db: AsyncSession,
    merchant_id: UUID,
    *,
    lock: bool = False,
    update_lock: bool = False,
) -> LoyaltySettings:
    query = select(LoyaltySettings).where(LoyaltySettings.merchant_id == merchant_id)
    if lock:
        query = query.with_for_update(read=not update_lock)
    settings = await db.scalar(query)
    if settings is None:
        raise HTTPException(404, "Merchant loyalty settings not found.")
    return settings


async def change_settings(
    db: AsyncSession, actor: UserSession, data: SettingsPatch
) -> SettingsResponse:
    if actor.profile.role != RoleName.MERCHANT_OWNER:
        raise HTTPException(403, "Merchant ownership required.")
    async with db.begin():
        scope = await lock_staff_scope(db, actor, LOYALTY_EARN)
        if scope.branch_id is not None:
            raise HTTPException(403, "Merchant ownership required.")
        settings = await get_settings(
            db, scope.merchant_id, lock=True, update_lock=True
        )
        changes = {
            key: value
            for key, value in data.model_dump(exclude_unset=True).items()
            if value != getattr(settings, key)
        }
        if changes:
            if settings.version == MAX_RULE_POINTS:
                raise HTTPException(409, "Loyalty settings version limit reached.")
            old = SettingsSnapshot.model_validate(settings).model_dump(mode="json")
            changes["version"] = settings.version + 1
            await crud.update(
                db,
                settings,
                changes,
                allowed_fields=(*SettingsPatch.model_fields, "version"),
            )
            record(
                db,
                actor_user_id=scope.user_id,
                merchant_id=scope.merchant_id,
                branch_id=None,
                action="loyalty.settings_changed",
                entity_type="merchant",
                entity_id=scope.merchant_id,
                details={
                    "old": old,
                    "new": SettingsSnapshot.model_validate(settings).model_dump(
                        mode="json"
                    ),
                },
            )
        return SettingsResponse.model_validate(settings)


_EARNING_FIELDS = frozenset(SettingsPatch.model_fields) - {
    "currency",
    "allow_cross_branch_redemption",
}


async def switch_program(
    db: AsyncSession, actor: UserSession, data: ProgramSwitch
) -> SettingsResponse:
    if actor.profile.role != RoleName.MERCHANT_OWNER:
        raise HTTPException(403, "Merchant ownership required.")
    async with db.begin():
        scope = await lock_staff_scope(db, actor, LOYALTY_EARN)
        settings = await get_settings(
            db, scope.merchant_id, lock=True, update_lock=True
        )
        if settings.version != data.expected_version:
            raise APIError(
                409, "STALE_LOYALTY_SETTINGS", "Reload the current loyalty program."
            )
        if settings.program_type == data.program_type:
            return SettingsResponse.model_validate(settings)
        if settings.version == MAX_RULE_POINTS:
            raise HTTPException(409, "Loyalty settings version limit reached.")
        outstanding = (
            select(Customer.id)
            .where(
                Customer.merchant_id == scope.merchant_id,
                Customer.points_balance != 0,
            )
            .exists()
        )
        allocations = (
            select(CustomerBranchBalance.customer_id)
            .where(
                CustomerBranchBalance.merchant_id == scope.merchant_id,
                CustomerBranchBalance.points_balance != 0,
            )
            .exists()
        )
        if await db.scalar(select(outstanding | allocations)):
            raise APIError(
                409,
                "LOYALTY_BALANCES_OUTSTANDING",
                "The loyalty program can only change when all balances are zero.",
            )
        old = SettingsSnapshot.model_validate(settings)
        saved = dict(settings.saved_earning_rules)
        saved[old.program_type.value] = old.model_dump(
            mode="json", include=_EARNING_FIELDS
        )
        previous = saved.get(
            data.program_type.value,
            {
                "earning_mode": "PURCHASE_BASED",
                "purchase_amount_per_rule": "10",
                "points_per_rule": 1,
                "rounding_mode": "FLOOR",
                "minimum_purchase_amount": "0",
                "maximum_points_per_transaction": None,
            },
        )
        settings.saved_earning_rules = saved
        settings.program_type = data.program_type
        settings.version += 1
        for key, value in (
            SettingsPatch.model_validate(previous)
            .model_dump(exclude_unset=True)
            .items()
        ):
            setattr(settings, key, value)
        await db.flush()
        await db.refresh(settings)
        await db.execute(
            select(
                func.wallet_queue_updates(scope.merchant_id, None, True),
                func.wallet_queue_google(scope.merchant_id, None, True, True),
            )
        )
        record(
            db,
            actor_user_id=scope.user_id,
            merchant_id=scope.merchant_id,
            branch_id=None,
            action="loyalty.program_switched",
            entity_type="merchant",
            entity_id=scope.merchant_id,
            details={"from": old.program_type.value, "to": settings.program_type.value},
        )
        return SettingsResponse.model_validate(settings)


async def operation_branch(
    db: AsyncSession, scope: StaffScope, branch_id: UUID | None, *, lock: bool
) -> UUID:
    if scope.branch_id is not None:
        if branch_id is not None and branch_id != scope.branch_id:
            raise HTTPException(403, "Use your assigned branch for loyalty operations.")
        return scope.branch_id
    if branch_id is None:
        raise HTTPException(422, "Select an active branch for the loyalty operation.")
    await branch_for_merchant(
        db, scope.merchant_id, branch_id, lock=lock, active_only=True
    )
    if not lock:
        await require_coverage(db, scope.merchant_id, branch_id)
    return branch_id


async def lookup(
    db: AsyncSession,
    scope: StaffScope,
    code: str | None = None,
    *,
    phone: str | None = None,
) -> CustomerIdentity:
    identity = Customer.loyalty_code == code
    if phone is not None:
        try:
            identity = Customer.phone == normalize_phone(phone)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        if scope.branch_id is not None:
            identity &= Customer.registration_branch_id == scope.branch_id
    customer = (
        (
            await db.execute(
                select(
                    Customer.id,
                    Customer.full_name,
                    Customer.loyalty_code,
                    Customer.points_balance,
                    customer_voucher(scope.branch_id).label("voucher_balance"),
                ).where(
                    Customer.merchant_id == scope.merchant_id,
                    identity,
                    Customer.is_active.is_(True),
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    if customer is None:
        raise HTTPException(404, "Customer not found.")
    return CustomerIdentity.model_validate(customer)


def _earning_preview(
    customer: Customer,
    settings: LoyaltySettings,
    branch_id: UUID,
    data: PreviewInput,
    quantity: int | None,
    products: list[PurchasedProduct],
) -> PreviewResponse:
    points = calculate_points(
        settings, data.purchase_amount, data.manual_points, quantity
    )
    balance_after = customer.points_balance + points
    if balance_after > MAX_BALANCE:
        raise HTTPException(422, "Earning would exceed the supported points balance.")
    return PreviewResponse(
        customer=CustomerIdentity(id=customer.id, full_name=customer.full_name),
        branch_id=branch_id,
        balance_before=customer.points_balance,
        calculated_points=points,
        balance_after=balance_after,
        purchase_amount=data.purchase_amount,
        purchase_quantity=quantity or None,
        products=products,
        currency=settings.currency,
        settings_version=settings.version,
        program_type=settings.program_type,
    )


async def preview(
    db: AsyncSession, scope: StaffScope, data: PreviewInput
) -> PreviewResponse:
    branch_id = await operation_branch(db, scope, data.branch_id, lock=False)
    customer, settings = await preview_inputs(db, scope, data.customer_id)
    quantity, products = await resolve_purchase(db, settings, branch_id, data)
    return _earning_preview(customer, settings, branch_id, data, quantity, products)


async def preview_inputs(
    db: AsyncSession, scope: StaffScope, customer_id: UUID
) -> tuple[Customer, LoyaltySettings]:
    row = (
        await db.execute(
            select(Customer, LoyaltySettings)
            .outerjoin(
                LoyaltySettings,
                LoyaltySettings.merchant_id == Customer.merchant_id,
            )
            .where(
                Customer.id == customer_id,
                Customer.merchant_id == scope.merchant_id,
                Customer.is_active.is_(True),
            )
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Customer not found.")
    customer, settings = row
    if settings is None:
        raise HTTPException(404, "Merchant loyalty settings not found.")
    return customer, settings


def fingerprint_request(
    scope: StaffScope, branch_id: UUID, data: BaseModel, operation: str
) -> str:
    excluded = {"idempotency_key", "branch_id"}
    # Keep the exact payload of Task 05 requests so old retries remain valid.
    if isinstance(data, ReversalInput) and data.benefit_reversed_confirmed is None:
        excluded.add("benefit_reversed_confirmed")
    if isinstance(data, EarnInput):
        if data.purchase_quantity is None:
            excluded.add("purchase_quantity")
        if not data.products:
            excluded.add("products")
    payload = data.model_dump_json(exclude=excluded)
    return sha256(
        f"{operation}:{scope.user_id}:{branch_id}:{payload}".encode()
    ).hexdigest()


async def idempotent_result(
    db: AsyncSession,
    scope: StaffScope,
    key: UUID,
    fingerprint: str,
) -> TransactionResponse | None:
    existing = await db.scalar(
        select(LoyaltyTransaction).where(
            LoyaltyTransaction.merchant_id == scope.merchant_id,
            LoyaltyTransaction.idempotency_key == key,
        )
    )
    if existing is None:
        return None
    if existing.request_hash != fingerprint:
        raise APIError(
            409,
            "IDEMPOTENCY_CONFLICT",
            "Idempotency key already used for a different loyalty request.",
        )
    allocations = await transaction_allocations(
        db, scope.merchant_id, existing.id, branch_id=scope.branch_id
    )
    return show_allocations(
        TransactionResponse.model_validate(existing), allocations, scope.branch_id
    )


async def apply_transaction(
    db: AsyncSession,
    scope: StaffScope,
    transaction: LoyaltyTransaction,
    allocations: dict[UUID, int],
    balances: dict[UUID, int],
) -> TransactionResponse:
    # All point writers already hold the customer row lock, including when a branch balance is first created.
    branch_write = insert(CustomerBranchBalance.__table__)
    await db.execute(
        branch_write.on_conflict_do_update(
            index_elements=[
                CustomerBranchBalance.customer_id,
                CustomerBranchBalance.branch_id,
            ],
            set_={
                "points_balance": branch_write.excluded.points_balance,
                "updated_at": branch_write.excluded.updated_at,
            },
        ),
        [
            {
                "merchant_id": transaction.merchant_id,
                "customer_id": transaction.customer_id,
                "branch_id": branch,
                "points_balance": balances.get(branch, 0) + delta,
            }
            for branch, delta in sorted(allocations.items())
        ],
    )
    if transaction.points_delta:
        # The customer timestamp binds enrollment proofs to profile changes.
        await db.execute(
            update(Customer)
            .where(
                Customer.id == transaction.customer_id,
                Customer.merchant_id == transaction.merchant_id,
            )
            .values(
                points_balance=transaction.balance_after, updated_at=Customer.updated_at
            )
        )
    await crud.create(db, transaction)
    await db.execute(
        insert(LoyaltyTransactionAllocation),
        [
            {
                "merchant_id": transaction.merchant_id,
                "transaction_id": transaction.id,
                "branch_id": branch,
                "points_delta": delta,
            }
            for branch, delta in allocations.items()
        ],
    )
    details = {
        "customer_id": str(transaction.customer_id),
        "points_delta": transaction.points_delta,
    }
    if transaction.purchase_quantity is not None:
        details["purchase_quantity"] = transaction.purchase_quantity
    if transaction.reward_id is not None:
        details["reward_id"] = str(transaction.reward_id)
    if transaction.reversed_transaction_id is not None:
        details["original_transaction_id"] = str(transaction.reversed_transaction_id)
        if transaction.reward_id is not None:
            details["benefit_reversed_confirmed"] = True
    record(
        db,
        actor_user_id=transaction.actor_user_id,
        merchant_id=transaction.merchant_id,
        branch_id=transaction.branch_id,
        action=f"loyalty.{transaction.transaction_type.value.lower()}",
        entity_type="loyalty_transaction",
        entity_id=transaction.id,
        details=details,
    )
    return show_allocations(
        TransactionResponse.model_validate(transaction), allocations, scope.branch_id
    )


def translate_conflict(exc: IntegrityError) -> None:
    constraint = getattr(exc.orig.__cause__, "constraint_name", None)
    if getattr(exc.orig, "sqlstate", None) == "23505":
        if constraint == "uq_loyalty_transactions_idempotency":
            raise APIError(
                409,
                "IDEMPOTENCY_CONFLICT",
                "Idempotency key already used for a different loyalty request.",
            ) from None
        if constraint == "uq_loyalty_transactions_reversal":
            raise APIError(
                409,
                "TRANSACTION_ALREADY_REVERSED",
                "This transaction has already been reversed.",
            ) from None


async def earn(
    db: AsyncSession, actor: UserSession, data: EarnInput
) -> TransactionResponse:
    try:
        async with db.begin():
            scope = await lock_staff_scope(
                db, actor, LOYALTY_EARN, check_coverage=False
            )
            branch_id = await operation_branch(db, scope, data.branch_id, lock=True)
            settings = await get_settings(db, scope.merchant_id, lock=True)
            customer = await scoped_customer(
                db, scope.merchant_id, data.customer_id, lock=True, active_only=True
            )
            await require_locked_operation_access(db, actor, scope, branch_id)
            fingerprint = fingerprint_request(scope, branch_id, data, "earn")
            previous = await idempotent_result(
                db, scope, data.idempotency_key, fingerprint
            )
            if previous is not None:
                return previous
            if (
                settings.version != data.settings_version
                or customer.points_balance != data.expected_balance_before
            ):
                raise APIError(
                    409,
                    "STALE_PREVIEW",
                    "Loyalty settings or balance changed. Request a new preview.",
                )
            quantity, products = await resolve_purchase(db, settings, branch_id, data)
            calculated = _earning_preview(
                customer, settings, branch_id, data, quantity, products
            )
            balances = await branch_balances(
                db, scope.merchant_id, customer.id, branch_id=branch_id
            )
            result = await apply_transaction(
                db,
                scope,
                LoyaltyTransaction(
                    merchant_id=scope.merchant_id,
                    branch_id=branch_id,
                    customer_id=customer.id,
                    actor_user_id=scope.user_id,
                    transaction_type=TransactionType.EARN,
                    program_type=settings.program_type,
                    purchase_amount=calculated.purchase_amount,
                    purchase_quantity=calculated.purchase_quantity,
                    product_snapshot=[line.model_dump(mode="json") for line in products]
                    or None,
                    currency=calculated.currency,
                    points_delta=calculated.calculated_points,
                    balance_before=calculated.balance_before,
                    balance_after=calculated.balance_after,
                    idempotency_key=data.idempotency_key,
                    request_hash=fingerprint,
                    settings_snapshot=SettingsSnapshot.model_validate(
                        settings
                    ).model_dump(mode="json"),
                ),
                {branch_id: calculated.calculated_points},
                balances,
            )
            if calculated.calculated_points:
                await reward_alerts.enqueue(
                    db, result, settings, balances.get(branch_id, 0)
                )
            return result
    except IntegrityError as exc:
        translate_conflict(exc)
        raise


async def reverse(
    db: AsyncSession,
    actor: UserSession,
    transaction_id: UUID,
    data: ReversalInput,
) -> TransactionResponse:
    try:
        async with db.begin():
            scope = await lock_staff_scope(
                db, actor, LOYALTY_REVERSE, check_coverage=False
            )
            branch_id = await operation_branch(db, scope, data.branch_id, lock=True)
            settings = await get_settings(db, scope.merchant_id, lock=True)
            query = history.visible_transactions(
                scope.merchant_id, scope.branch_id
            ).where(LoyaltyTransaction.id == transaction_id)
            original = await db.scalar(query)
            if original is None:
                raise HTTPException(404, "Loyalty transaction not found.")
            if original.transaction_type == TransactionType.REVERSAL:
                raise HTTPException(409, "A reversal cannot be reversed.")
            customer = await scoped_customer(
                db, scope.merchant_id, original.customer_id, lock=True
            )
            await require_locked_operation_access(db, actor, scope, branch_id)
            fingerprint = fingerprint_request(
                scope, branch_id, data, f"reverse:{transaction_id}"
            )
            previous = await idempotent_result(
                db, scope, data.idempotency_key, fingerprint
            )
            if previous is not None:
                return previous
            if original.program_type != settings.program_type:
                raise APIError(
                    409,
                    "INACTIVE_LOYALTY_UNIT",
                    "The transaction belongs to a different loyalty program.",
                )
            if (
                original.transaction_type == TransactionType.REDEEM
                and data.benefit_reversed_confirmed is not True
            ):
                raise HTTPException(
                    422,
                    "Confirm that the reward was not delivered or its benefit has been reversed.",
                )
            if (
                await db.scalar(
                    select(LoyaltyTransaction.id).where(
                        LoyaltyTransaction.reversed_transaction_id == original.id,
                    )
                )
                is not None
            ):
                raise APIError(
                    409,
                    "TRANSACTION_ALREADY_REVERSED",
                    "This transaction has already been reversed.",
                )
            balances = await branch_balances(db, scope.merchant_id, customer.id)
            if (
                original.transaction_type == TransactionType.EARN
                and balances.get(original.branch_id, 0) < original.points_delta
            ):
                raise APIError(
                    409,
                    "INSUFFICIENT_POINTS",
                    "Insufficient points at the original earning branch.",
                )
            updated_total = customer.points_balance - original.points_delta
            if updated_total > MAX_BALANCE:
                raise HTTPException(
                    409, "Reversal would exceed the supported points balance."
                )
            original_allocations = await transaction_allocations(
                db, scope.merchant_id, original.id
            )
            return await apply_transaction(
                db,
                scope,
                LoyaltyTransaction(
                    merchant_id=scope.merchant_id,
                    branch_id=branch_id,
                    customer_id=customer.id,
                    actor_user_id=scope.user_id,
                    transaction_type=TransactionType.REVERSAL,
                    program_type=original.program_type,
                    product_snapshot=original.product_snapshot,
                    purchase_amount=original.purchase_amount,
                    currency=original.currency,
                    points_delta=-original.points_delta,
                    balance_before=customer.points_balance,
                    balance_after=updated_total,
                    reward_id=original.reward_id,
                    reward_snapshot=original.reward_snapshot,
                    settings_snapshot=original.settings_snapshot,
                    reversed_transaction_id=original.id,
                    reversal_reason=data.reason,
                    idempotency_key=data.idempotency_key,
                    request_hash=fingerprint,
                ),
                {source: -delta for source, delta in original_allocations.items()},
                balances,
            )
    except IntegrityError as exc:
        translate_conflict(exc)
        raise

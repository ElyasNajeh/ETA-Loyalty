from decimal import Decimal
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import APIError
from app.core.security import scoped_digest
from app.features.auth.dependency import UserSession
from app.features.authorization.registry import REWARDS_REDEEM
from app.features.authorization.staff import (
    StaffScope,
    lock_staff_scope,
    require_locked_operation_access,
)
from app.features.customers.model import Customer
from app.features.customers.service import customer_match, scoped_customer
from app.features.loyalty import service as ledger
from app.features.loyalty.balances import branch_balances, redeemable_balance
from app.features.loyalty.model import LoyaltyTransaction, TransactionType
from app.features.loyalty.schema import (
    CustomerIdentity,
    SettingsSnapshot,
    TransactionResponse,
)
from app.features.rewards import service
from app.features.rewards.redemption_schema import (
    ConfirmRedemption,
    RedemptionLookup,
    RedemptionPreview,
    RedemptionPreviewInput,
    RewardEligibility,
)
from app.features.rewards.schema import RewardFilters, RewardResponse, RewardSnapshot
from app.features.rewards.value import maximum_value, point_cost
from app.shared.pagination import PaginatedResponse, paginate


async def find_customer(
    db: AsyncSession,
    scope: StaffScope,
    data: RedemptionLookup,
) -> PaginatedResponse[CustomerIdentity]:
    if data.loyalty_code is not None or data.phone is not None:
        match = await ledger.lookup(db, scope, data.loyalty_code, phone=data.phone)
        return PaginatedResponse(
            items=[match] if data.page == 1 else [],
            total=1,
            page=data.page,
            page_size=data.page_size,
            total_pages=1,
        )
    query = (
        select(Customer.id, Customer.full_name)
        .where(
            Customer.merchant_id == scope.merchant_id,
            Customer.is_active.is_(True),
            customer_match(data.search or ""),
        )
        .order_by(Customer.full_name, Customer.id)
    )
    return await paginate(
        db,
        query,
        CustomerIdentity,
        page=data.page,
        page_size=data.page_size,
        use_mappings=True,
    )


def _balance_revision(
    customer: Customer, balances: dict[UUID, int], amount: str | None = None
) -> str:
    # Bind the preview to the source balances without disclosing those balances to other branches.
    branches = ",".join(
        f"{branch}:{points}" for branch, points in sorted(balances.items()) if points
    )
    payload = (
        f"{customer.merchant_id}:{customer.id}:{customer.points_balance}:{branches}"
    )
    if amount is not None:
        payload += f":voucher:{amount}"
    return scoped_digest("loyalty/redemption-balance/v1", payload.encode()).hex()


def _eligibility(reward, available: int) -> RewardEligibility:
    maximum = maximum_value(reward, available)
    return RewardEligibility(
        **RewardResponse.model_validate(reward).model_dump(),
        eligible=maximum >= 1
        if maximum is not None
        else reward.points_required <= available,
        maximum_voucher_amount=str(maximum) if maximum is not None else None,
    )


def _quote_cost(reward, amount: str | None, available: int) -> int:
    maximum = maximum_value(reward, available)
    if maximum is None and amount is None:
        return reward.points_required
    if maximum is None or amount is None:
        raise APIError(
            422,
            "VOUCHER_AMOUNT_REQUIRED",
            "Choose a whole amount for a points voucher.",
        )
    if int(amount) > maximum:
        raise APIError(
            409, "INSUFFICIENT_POINTS", "Insufficient points available at this branch."
        )
    return point_cost(reward, int(amount))


async def preview(
    db: AsyncSession, scope: StaffScope, data: RedemptionPreviewInput
) -> RedemptionPreview:
    async with db.begin():
        await db.execute(
            text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        )
        branch_id = await ledger.operation_branch(db, scope, data.branch_id, lock=False)
        customer, settings = await ledger.preview_inputs(db, scope, data.customer_id)
        balances = await branch_balances(db, scope.merchant_id, customer.id)
        available = redeemable_balance(
            customer.points_balance,
            balances,
            branch_id,
            settings.allow_cross_branch_redemption,
        )
        selected = None
        points = None
        remaining_value = None
        if data.reward_id is not None:
            reward = await service.scoped_reward(
                db,
                scope.merchant_id,
                data.reward_id,
                active_only=True,
                program_type=settings.program_type,
            )
            selected = _eligibility(reward, available)
            if (
                data.voucher_amount is not None
                or selected.maximum_voucher_amount is None
            ):
                points = _quote_cost(reward, data.voucher_amount, available)
                if points > available:
                    points = None
                elif data.voucher_amount is not None:
                    remaining_value = str(maximum_value(reward, available - points))
        page = await service.list_rewards(
            db,
            scope.merchant_id,
            RewardFilters(
                is_active=True,
                page=data.page,
                page_size=data.page_size,
            ),
        )
        return RedemptionPreview(
            program_type=settings.program_type,
            customer=CustomerIdentity(id=customer.id, full_name=customer.full_name),
            branch_id=branch_id,
            points_balance=customer.points_balance,
            redeemable_balance=available,
            rewards=PaginatedResponse(
                **page.model_dump(exclude={"items"}),
                items=[_eligibility(item, available) for item in page.items],
            ),
            selected_reward=selected,
            settings_version=settings.version,
            reward_revision=selected.updated_at if selected is not None else None,
            voucher_amount=data.voucher_amount,
            points_to_deduct=points,
            remaining_voucher_amount=remaining_value,
            expected_remaining_balance=customer.points_balance - points
            if points is not None
            else None,
            balance_revision=_balance_revision(customer, balances, data.voucher_amount),
            allow_cross_branch_redemption=settings.allow_cross_branch_redemption,
        )


def _deductions(
    balances: dict[UUID, int], branch_id: UUID, points: int, cross_branch: bool
) -> dict[UUID, int]:
    sources = [branch_id]
    if cross_branch:
        sources.extend(sorted(branch for branch in balances if branch != branch_id))
    allocations: dict[UUID, int] = {}
    for source in sources:
        taken = min(points, balances.get(source, 0))
        if taken:
            allocations[source] = -taken
            points -= taken
        if points == 0:
            return allocations
    raise APIError(
        409, "INSUFFICIENT_POINTS", "Insufficient points available at this branch."
    )


async def confirm(
    db: AsyncSession, actor: UserSession, data: ConfirmRedemption
) -> TransactionResponse:
    try:
        async with db.begin():
            scope = await lock_staff_scope(
                db, actor, REWARDS_REDEEM, check_coverage=False
            )
            branch_id = await ledger.operation_branch(
                db, scope, data.branch_id, lock=True
            )
            settings = await ledger.get_settings(db, scope.merchant_id, lock=True)
            reward = await service.scoped_reward(
                db, scope.merchant_id, data.reward_id, lock=True
            )
            customer = await scoped_customer(
                db, scope.merchant_id, data.customer_id, lock=True, active_only=True
            )
            await require_locked_operation_access(db, actor, scope, branch_id)
            fingerprint = ledger.fingerprint_request(scope, branch_id, data, "redeem")
            previous = await ledger.idempotent_result(
                db, scope, data.idempotency_key, fingerprint
            )
            if previous is not None:
                return previous
            if (
                not reward.is_active
                or reward.program_type != settings.program_type
                or settings.version != data.settings_version
                or reward.updated_at != data.reward_revision
            ):
                raise APIError(
                    409,
                    "STALE_PREVIEW",
                    "Reward or loyalty settings changed. Request a new preview.",
                )
            balances = await branch_balances(db, scope.merchant_id, customer.id)
            if data.balance_revision != _balance_revision(
                customer, balances, data.voucher_amount
            ):
                raise APIError(
                    409,
                    "STALE_PREVIEW",
                    "Loyalty balance changed. Request a new preview.",
                )
            available = redeemable_balance(
                customer.points_balance,
                balances,
                branch_id,
                settings.allow_cross_branch_redemption,
            )
            points = _quote_cost(reward, data.voucher_amount, available)
            if points > available:
                raise APIError(
                    409,
                    "INSUFFICIENT_POINTS",
                    "Insufficient points available at this branch.",
                )
            allocations = _deductions(
                balances, branch_id, points, settings.allow_cross_branch_redemption
            )
            return await ledger.apply_transaction(
                db,
                scope,
                LoyaltyTransaction(
                    merchant_id=scope.merchant_id,
                    branch_id=branch_id,
                    customer_id=customer.id,
                    actor_user_id=scope.user_id,
                    transaction_type=TransactionType.REDEEM,
                    program_type=settings.program_type,
                    currency=reward.currency or settings.currency,
                    points_delta=-points,
                    balance_before=customer.points_balance,
                    balance_after=customer.points_balance - points,
                    settings_snapshot=SettingsSnapshot.model_validate(
                        settings
                    ).model_dump(mode="json"),
                    reward_id=reward.id,
                    reward_snapshot=RewardSnapshot.model_validate(reward)
                    .model_copy(
                        update={"redeemed_value": Decimal(data.voucher_amount)}
                        if data.voucher_amount
                        else {}
                    )
                    .model_dump(
                        mode="json",
                        exclude_none=False,
                        exclude={"redeemed_value"}
                        if data.voucher_amount is None
                        else None,
                    ),
                    idempotency_key=data.idempotency_key,
                    request_hash=fingerprint,
                ),
                allocations,
                balances,
            )
    except IntegrityError as exc:
        ledger.translate_conflict(exc)
        raise

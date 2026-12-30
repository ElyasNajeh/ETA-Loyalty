import logging
from uuid import UUID, uuid4

from anyio import to_thread
from fastapi import HTTPException, UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import APIError
from app.core.logging import log_event
from app.features.audit.service import record
from app.features.auth.dependency import UserSession
from app.features.authorization.staff import lock_owner_merchant
from app.features.loyalty.model import LoyaltySettings, LoyaltyTransaction, ProgramType
from app.features.loyalty.service import get_settings
from app.features.rewards.model import Reward
from app.features.rewards.schema import (
    MONETARY_TYPES,
    NO_VALUE_TYPES,
    RewardCreate,
    RewardFilters,
    RewardPatch,
    RewardResponse,
    validate_reward_value,
)
from app.shared import crud
from app.shared.bilingual import bilingual_values, translated_search, translated_sort
from app.shared.images import normalize_upload, read_image, remove_image, write_image
from app.shared.pagination import PaginatedResponse, paginate

_COLLECTION = "reward-images"


async def scoped_reward(
    db: AsyncSession,
    merchant_id: UUID,
    reward_id: UUID,
    *,
    active_only: bool = False,
    lock: bool = False,
    update_lock: bool = False,
    program_type: ProgramType | None = None,
) -> Reward:
    query = select(Reward).where(
        Reward.merchant_id == merchant_id, Reward.id == reward_id
    )
    if program_type is not None:
        query = query.where(Reward.program_type == program_type)
    if active_only:
        query = query.where(Reward.is_active.is_(True))
    if lock or update_lock:
        query = query.with_for_update(read=not update_lock)
    reward = await db.scalar(query)
    if reward is None:
        raise HTTPException(404, "Reward not found.")
    return reward


async def list_rewards(
    db: AsyncSession, merchant_id: UUID, filters: RewardFilters
) -> PaginatedResponse[RewardResponse]:
    current = (
        select(LoyaltySettings.program_type)
        .where(LoyaltySettings.merchant_id == merchant_id)
        .scalar_subquery()
    )
    query = select(Reward).where(
        Reward.merchant_id == merchant_id, Reward.program_type == current
    )
    if filters.is_active is not None:
        query = query.where(Reward.is_active.is_(filters.is_active))
    if filters.reward_type is not None:
        query = query.where(Reward.reward_type == filters.reward_type)
    if filters.search:
        query = query.where(
            translated_search(Reward, filters.search, "name", "description")
        )
    sort = (
        translated_sort(Reward, "name", filters.sort_language)
        if filters.sort_by == "name"
        else getattr(Reward, filters.sort_by)
    )
    if filters.sort_direction == "asc":
        query = query.order_by(sort.asc().nulls_last(), Reward.id.asc())
    else:
        query = query.order_by(sort.desc().nulls_last(), Reward.id.desc())
    return await paginate(
        db, query, RewardResponse, page=filters.page, page_size=filters.page_size
    )


def audit_reward(
    db: AsyncSession,
    actor: UserSession,
    merchant_id: UUID,
    action: str,
    reward_id: UUID | None,
    **details,
) -> None:
    record(
        db,
        actor_user_id=actor.profile.id,
        merchant_id=merchant_id,
        branch_id=None,
        action=f"reward.{action}",
        entity_type="reward" if reward_id is not None else "merchant",
        entity_id=reward_id or merchant_id,
        details=details,
    )


def _audit_values(reward: Reward) -> dict:
    return RewardResponse.model_validate(reward).model_dump(
        mode="json", exclude={"created_at", "updated_at"}
    )


async def active_reward(db: AsyncSession, merchant_id: UUID) -> RewardResponse | None:
    reward = await db.scalar(
        select(Reward)
        .where(
            Reward.merchant_id == merchant_id,
            Reward.is_active.is_(True),
        )
        .order_by(Reward.id)
        .limit(1)
    )
    return RewardResponse.model_validate(reward) if reward else None


async def _activate(
    db: AsyncSession,
    actor: UserSession,
    merchant_id: UUID,
    replacement: UUID | None,
    target: UUID | None = None,
) -> tuple | None:
    # Settings are locked exclusively before checking the slot, including an empty slot.
    current = await db.scalar(
        select(Reward)
        .where(
            Reward.merchant_id == merchant_id,
            Reward.is_active.is_(True),
        )
        .with_for_update()
    )
    if current is not None and current.id == target and replacement is None:
        return _voucher_rate(current)
    if current is not None and current.id != replacement:
        raise APIError(
            409,
            "ACTIVE_REWARD_CONFLICT",
            "Another reward is active. Confirm its replacement.",
        )
    if replacement is not None and (current is None or current.id == target):
        raise APIError(
            409,
            "ACTIVE_REWARD_CONFLICT",
            "The active reward changed. Review it before replacing.",
        )
    prior_rate = _voucher_rate(current) if current is not None else None
    if current is not None:
        old = _audit_values(current)
        await crud.update(
            db, current, {"is_active": False}, allowed_fields=("is_active",)
        )
        audit_reward(
            db,
            actor,
            merchant_id,
            "updated",
            current.id,
            old=old,
            new=_audit_values(current),
        )

    return prior_rate


def _voucher_rate(reward: Reward):
    if (
        reward.is_active
        and reward.reward_type == "VOUCHER"
        and reward.program_type == ProgramType.POINTS
    ):
        return reward.currency, reward.points_required, reward.reward_value
    return None


async def _queue_value_update(db: AsyncSession, merchant_id: UUID) -> None:
    await db.execute(
        select(
            func.wallet_queue_updates(merchant_id, None, True),
            func.wallet_queue_google(merchant_id, None, False, True),
        )
    )


async def create_reward(
    db: AsyncSession, actor: UserSession, merchant_id: UUID, data: RewardCreate
) -> RewardResponse:
    async with db.begin():
        await lock_owner_merchant(db, merchant_id, actor.claims)
        settings = await get_settings(db, merchant_id, lock=True, update_lock=True)
        currency = settings.currency if data.reward_type in MONETARY_TYPES else None
        values = bilingual_values(
            data.model_dump(exclude={"replace_active_reward_id"}),
            required=("name",),
            optional=("description",),
        )
        prior_rate = (
            await _activate(db, actor, merchant_id, data.replace_active_reward_id)
            if data.is_active
            else None
        )
        reward = await crud.create(
            db,
            Reward(
                merchant_id=merchant_id,
                program_type=settings.program_type,
                currency=currency,
                **values,
            ),
        )
        if prior_rate != _voucher_rate(reward):
            await _queue_value_update(db, merchant_id)
        audit_reward(
            db, actor, merchant_id, "created", reward.id, new=_audit_values(reward)
        )
        return RewardResponse.model_validate(reward)


async def update_reward(
    db: AsyncSession,
    actor: UserSession,
    merchant_id: UUID,
    reward_id: UUID,
    data: RewardPatch,
) -> RewardResponse:
    async with db.begin():
        await lock_owner_merchant(db, merchant_id, actor.claims)
        settings = await get_settings(db, merchant_id, lock=True, update_lock=True)
        reward = await scoped_reward(db, merchant_id, reward_id, update_lock=True)
        changes = bilingual_values(
            data.model_dump(exclude_unset=True, exclude={"replace_active_reward_id"}),
            previous=reward,
            required=("name",),
            optional=("description",),
        )
        kind = changes.get("reward_type", reward.reward_type)
        default_value = None if kind in NO_VALUE_TYPES else reward.reward_value
        amount = changes.get("reward_value", default_value)
        try:
            validate_reward_value(kind, amount)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        changes["reward_value"] = amount
        changes["currency"] = (
            (reward.currency or settings.currency) if kind in MONETARY_TYPES else None
        )
        before = _voucher_rate(reward)
        if changes.get("is_active", reward.is_active) and (
            "is_active" in changes or data.replace_active_reward_id
        ):
            if reward.program_type != settings.program_type:
                raise APIError(
                    409,
                    "REWARD_PROGRAM_MISMATCH",
                    "Activate a reward for the current loyalty program.",
                )
            before = await _activate(
                db, actor, merchant_id, data.replace_active_reward_id, reward.id
            )
        if any(getattr(reward, name) != value for name, value in changes.items()):
            old = _audit_values(reward)
            await crud.update(
                db,
                reward,
                changes,
                allowed_fields=(
                    *RewardPatch.model_fields,
                    "name",
                    "description",
                    "currency",
                ),
            )
            audit_reward(
                db,
                actor,
                merchant_id,
                "updated",
                reward.id,
                old=old,
                new=_audit_values(reward),
            )
        if before != _voucher_rate(reward):
            await _queue_value_update(db, merchant_id)
        return RewardResponse.model_validate(reward)


async def _remove_unreferenced(
    db: AsyncSession, merchant_id: UUID, reward_id: UUID, reference: str
) -> None:
    try:
        async with db.begin():
            current = await db.scalar(
                select(Reward.image_path)
                .where(
                    Reward.merchant_id == merchant_id,
                    Reward.id == reward_id,
                )
                .with_for_update(read=True)
            )
            if current != reference:
                await to_thread.run_sync(
                    remove_image, _COLLECTION, merchant_id, reference
                )
    except Exception as exc:
        log_event(
            logging.WARNING, "reward_image_cleanup_failed", error=type(exc).__name__
        )


async def delete_reward(
    db: AsyncSession, actor: UserSession, merchant_id: UUID, reward_id: UUID
) -> None:
    async with db.begin():
        await lock_owner_merchant(db, merchant_id, actor.claims)
        reward = await scoped_reward(db, merchant_id, reward_id, update_lock=True)
        has_redemptions = await db.scalar(
            select(
                select(LoyaltyTransaction.id)
                .where(
                    LoyaltyTransaction.merchant_id == merchant_id,
                    LoyaltyTransaction.reward_id == reward_id,
                )
                .exists()
            )
        )
        if has_redemptions:
            raise HTTPException(
                409,
                "A reward with redemption history cannot be deleted. Deactivate it instead.",
            )
        reference = reward.image_path
        audit_reward(
            db, actor, merchant_id, "deleted", reward.id, old=_audit_values(reward)
        )
        await db.delete(reward)
        if _voucher_rate(reward) is not None:
            await _queue_value_update(db, merchant_id)
    if reference is not None:
        await _remove_unreferenced(db, merchant_id, reward_id, reference)


async def replace_reward_image(
    db: AsyncSession,
    actor: UserSession,
    merchant_id: UUID,
    reward_id: UUID,
    file: UploadFile,
) -> RewardResponse:
    normalized = await normalize_upload(file, "reward image")
    reference = f"{uuid4().hex}.png"
    writing = False
    try:
        async with db.begin():
            await lock_owner_merchant(db, merchant_id, actor.claims)
            reward = await scoped_reward(db, merchant_id, reward_id, update_lock=True)
            old_reference = reward.image_path
            writing = True
            await to_thread.run_sync(
                write_image, _COLLECTION, merchant_id, reference, normalized
            )
            await crud.update(
                db, reward, {"image_path": reference}, allowed_fields={"image_path"}
            )
            audit_reward(
                db,
                actor,
                merchant_id,
                "image_replaced",
                reward.id,
                old=old_reference,
                new=reference,
            )
    except Exception:
        if writing:
            await _remove_unreferenced(db, merchant_id, reward_id, reference)
        raise
    if old_reference is not None:
        await _remove_unreferenced(db, merchant_id, reward_id, old_reference)
    return RewardResponse.model_validate(reward)


async def clear_reward_image(
    db: AsyncSession, actor: UserSession, merchant_id: UUID, reward_id: UUID
) -> None:
    async with db.begin():
        await lock_owner_merchant(db, merchant_id, actor.claims)
        reward = await scoped_reward(db, merchant_id, reward_id, update_lock=True)
        reference = reward.image_path
        if reference is not None:
            await crud.update(
                db, reward, {"image_path": None}, allowed_fields={"image_path"}
            )
            audit_reward(
                db, actor, merchant_id, "image_removed", reward.id, old=reference
            )
    if reference is not None:
        await _remove_unreferenced(db, merchant_id, reward_id, reference)


async def read_reward_image(
    db: AsyncSession, merchant_id: UUID, reward_id: UUID
) -> bytes:
    # Keep the reference locked until its file is read so a concurrent replacement cannot unlink it first.
    reward = await scoped_reward(db, merchant_id, reward_id, lock=True)
    if reward.image_path is not None:
        try:
            return await to_thread.run_sync(
                read_image, _COLLECTION, merchant_id, reward.image_path
            )
        except (OSError, ValueError):
            log_event(logging.WARNING, "reward_image_unavailable")
    raise HTTPException(404, "Reward image not found.")

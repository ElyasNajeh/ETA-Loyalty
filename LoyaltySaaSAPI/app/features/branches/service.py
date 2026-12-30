import logging
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import log_event
from app.core.security import TokenClaims
from app.features.audit.service import record
from app.features.auth.dependency import UserSession
from app.features.auth.sessions import revoke_scope_sessions
from app.features.authorization.registry import RoleName
from app.features.authorization.staff import lock_owner_merchant, lock_role_session
from app.features.authorization.tenant import lock_merchant
from app.features.branches.model import Branch
from app.features.branches.schema import (
    DEFAULT_PROXIMITY_RADIUS,
    BranchCreate,
    BranchFilters,
    BranchResponse,
    BranchUpdate,
    validate_locations,
)
from app.features.rewards.value import has_active_voucher
from app.features.subscriptions.access import SubscriptionRule, require_coverage
from app.shared import crud
from app.shared.bilingual import bilingual_values, translated_search, translated_sort
from app.shared.pagination import PaginatedResponse, paginate

_COORDINATE_FIELDS = {"latitude", "longitude"}
_PROVIDER_FLAGS = {"apple_proximity_enabled", "google_proximity_enabled"}
_OWNER_PROXIMITY_FIELDS = {
    *_PROVIDER_FLAGS,
    "location_label",
    "approach_locations",
    "proximity_enabled",
    "proximity_radius",
    "proximity_message",
    "proximity_message_ar",
    "proximity_message_en",
}
_PROXIMITY_FIELDS = _COORDINATE_FIELDS | _OWNER_PROXIMITY_FIELDS


async def branch_for_merchant(
    db: AsyncSession,
    merchant_id: UUID,
    branch_id: UUID,
    *,
    lock: bool = False,
    active_only: bool = False,
) -> Branch:
    query = select(Branch).where(
        Branch.merchant_id == merchant_id, Branch.id == branch_id
    )
    if active_only:
        query = query.where(Branch.is_active.is_(True))
    if lock:
        query = query.with_for_update(read=active_only)
    branch = await db.scalar(query)
    if branch is None:
        raise HTTPException(404, "Branch not found.")
    return branch


async def list_branches(
    db: AsyncSession,
    merchant_id: UUID,
    filters: BranchFilters,
) -> PaginatedResponse[BranchResponse]:
    sort = (
        translated_sort(Branch, "name", filters.sort_language)
        if filters.sort_by == "name"
        else Branch.created_at
    )
    order = sort.desc() if filters.sort_direction == "desc" else sort.asc()
    query = (
        select(Branch)
        .where(Branch.merchant_id == merchant_id)
        .order_by(order.nulls_last(), Branch.id)
    )
    if filters.is_active is not None:
        query = query.where(Branch.is_active.is_(filters.is_active))
    if filters.search:
        query = query.where(
            translated_search(
                Branch, filters.search, "name", "address", "proximity_message"
            )
        )
    return await paginate(
        db, query, BranchResponse, page=filters.page, page_size=filters.page_size
    )


async def insert_branch(
    db: AsyncSession, merchant_id: UUID, data: BranchCreate
) -> Branch:
    fields = bilingual_values(
        data.model_dump(mode="json"),
        required=("name", "address"),
        optional=("proximity_message",),
    )
    fields["proximity_radius"] = fields["proximity_radius"] or DEFAULT_PROXIMITY_RADIUS
    fields.update(dict.fromkeys(_PROVIDER_FLAGS, fields["proximity_enabled"]))
    return await crud.create(db, Branch(merchant_id=merchant_id, **fields))


async def create_branch(
    db: AsyncSession,
    admin: TokenClaims,
    merchant_id: UUID,
    data: BranchCreate,
    *,
    cover_trial: bool = False,
) -> BranchResponse:
    async with db.begin():
        await lock_role_session(db, admin, RoleName.SUPER_ADMIN)
        await lock_merchant(db, merchant_id, exclusive=True, active_only=False)
        if cover_trial:
            raise SubscriptionRule(
                "INDEPENDENT_TRIAL_REQUIRED",
                "Grant a separate trial after creating the branch.",
                status=422,
            )
        branch = await insert_branch(db, merchant_id, data)
        if (
            branch.proximity_enabled
            or branch.latitude is not None
            or branch.longitude is not None
        ):
            record(
                db,
                actor_user_id=admin.user_id,
                merchant_id=merchant_id,
                branch_id=branch.id,
                action="branch.proximity_initialized",
                entity_type="branch",
                entity_id=branch.id,
                details={},
            )
    return BranchResponse.model_validate(branch)


async def update_branch(
    db: AsyncSession,
    merchant_id: UUID,
    branch_id: UUID,
    data: BranchUpdate,
    *,
    actor: UserSession,
) -> BranchResponse:
    patch = data.model_dump(mode="json", exclude_unset=True)
    changes_locations = bool(_PROXIMITY_FIELDS.intersection(patch))
    async with db.begin():
        if actor.profile.role == RoleName.MERCHANT_OWNER:
            # Serialize location changes across branches before the queue trigger ranks them.
            await lock_owner_merchant(
                db,
                merchant_id,
                actor.claims,
                exclusive=changes_locations,
                operational=False,
            )
        else:
            await lock_role_session(db, actor.claims, RoleName.SUPER_ADMIN)
            await lock_merchant(
                db, merchant_id, exclusive=changes_locations, active_only=False
            )
        branch = await branch_for_merchant(db, merchant_id, branch_id, lock=True)
        if actor.profile.role == RoleName.MERCHANT_OWNER:
            await require_coverage(db, merchant_id, branch_id)
        if (
            actor.profile.role != RoleName.MERCHANT_OWNER
            and _OWNER_PROXIMITY_FIELDS.intersection(patch)
        ):
            raise HTTPException(
                403, "Only the merchant owner can change branch proximity settings."
            )
        if "proximity_radius" in patch:
            patch["proximity_radius"] = (
                patch["proximity_radius"] or DEFAULT_PROXIMITY_RADIUS
            )
        if "proximity_enabled" in patch:
            patch.update(dict.fromkeys(_PROVIDER_FLAGS, patch["proximity_enabled"]))
        elif _PROVIDER_FLAGS.intersection(patch):
            patch["proximity_enabled"] = any(
                patch.get(flag, getattr(branch, flag)) for flag in _PROVIDER_FLAGS
            )
        latitude = patch.get("latitude", branch.latitude)
        longitude = patch.get("longitude", branch.longitude)
        if patch.get("proximity_enabled", branch.proximity_enabled) and (
            latitude is None or longitude is None
        ):
            raise HTTPException(
                422, "Enabled proximity requires latitude and longitude."
            )
        if _COORDINATE_FIELDS.intersection(patch) and (latitude is None) != (
            longitude is None
        ):
            raise HTTPException(
                422, "Provide both latitude and longitude, or clear both."
            )
        if changes_locations and (
            latitude is not None or "approach_locations" in patch
        ):
            locations = patch.get("approach_locations", branch.approach_locations)
            # A platform edit of the primary business coordinates is not a Wallet setup.
            require_second = (
                actor.profile.role == RoleName.MERCHANT_OWNER
                and patch.get("proximity_enabled", branch.proximity_enabled)
            )
            try:
                validate_locations(latitude, longitude, locations, require_second)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
        patch = bilingual_values(
            patch,
            previous=branch,
            required=("name", "address"),
            optional=("proximity_message",),
        )
        changed = sorted(
            name
            for name in _PROXIMITY_FIELDS | {"working_hours"}
            if name in patch and patch[name] != getattr(branch, name)
        )
        await crud.update(
            db,
            branch,
            patch,
            allowed_fields=(
                *BranchCreate.model_fields,
                *_PROVIDER_FLAGS,
                "name",
                "address",
                "proximity_message",
            ),
        )
        if changed:
            record(
                db,
                actor_user_id=actor.profile.id,
                merchant_id=merchant_id,
                branch_id=branch.id,
                action="branch.proximity_updated",
                entity_type="branch",
                entity_id=branch.id,
                details={"fields": changed},
            )
    return BranchResponse.model_validate(branch)


async def set_branch_status(
    db: AsyncSession,
    admin: TokenClaims,
    merchant_id: UUID,
    branch_id: UUID,
    active: bool,
) -> BranchResponse:
    async with db.begin():
        await lock_role_session(db, admin, RoleName.SUPER_ADMIN)
        await lock_merchant(db, merchant_id, exclusive=True, active_only=False)
        branch = await branch_for_merchant(db, merchant_id, branch_id, lock=True)
        status_changed = branch.is_active != active
        proximity_changed = status_changed and branch.proximity_enabled
        await crud.update(
            db, branch, {"is_active": active}, allowed_fields={"is_active"}
        )
        if status_changed and await db.scalar(select(has_active_voucher(merchant_id))):
            await db.execute(
                select(
                    func.wallet_queue_updates(merchant_id, None, True),
                    func.wallet_queue_google(merchant_id, None, False, True),
                )
            )
        if proximity_changed:
            record(
                db,
                actor_user_id=admin.user_id,
                merchant_id=merchant_id,
                branch_id=branch.id,
                action="branch.proximity_activation_changed",
                entity_type="branch",
                entity_id=branch.id,
                details={"branch_active": active},
            )
        if not active:
            await revoke_scope_sessions(db, merchant_id, branch_id=branch_id)
    log_event(logging.INFO, "branch_status_updated", active=active)
    return BranchResponse.model_validate(branch)

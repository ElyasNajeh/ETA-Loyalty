import asyncio
import logging
from datetime import datetime
from uuid import UUID

from sqlalchemy import case, func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import log_event
from app.db.database import SessionLocal
from app.features.branches.model import Branch
from app.features.merchants.model import Merchant
from app.features.rewards.value import has_active_voucher
from app.features.subscriptions.model import Subscription


def _wallet_work(merchant_id, *, status_changed: bool):
    has_locations = (
        select(Branch.id)
        .where(
            Branch.merchant_id == merchant_id,
            Branch.is_active,
            Branch.proximity_enabled,
        )
        .exists()
    )
    overflow = (
        select(
            func.coalesce(
                func.sum(1 + func.jsonb_array_length(Branch.approach_locations)), 0
            )
            > 10
        )
        .where(
            Branch.merchant_id == merchant_id,
            Branch.is_active,
            Branch.google_proximity_enabled,
        )
        .scalar_subquery()
    )
    voucher = has_active_voucher(merchant_id)
    apple = func.wallet_queue_updates(merchant_id, None, True)
    return (
        apple if status_changed else case((has_locations, apple)),
        case(
            (
                has_locations | voucher,
                func.wallet_queue_google(
                    merchant_id, None, has_locations, overflow | voucher
                ),
            ),
        ),
    )


async def queue_wallet(
    db: AsyncSession, merchant_id: UUID, *, status_changed: bool = False
) -> None:
    await db.execute(select(*_wallet_work(merchant_id, status_changed=status_changed)))


async def mark_expired(db: AsyncSession, merchant_id: UUID, now: datetime) -> None:
    await db.execute(
        update(Subscription)
        .where(
            Subscription.merchant_id == merchant_id,
            Subscription.expires_at <= now,
            Subscription.expiration_processed_at.is_(None),
        )
        .values(expiration_processed_at=now)
    )


async def process_expirations(db: AsyncSession) -> int:
    now = await db.scalar(select(func.statement_timestamp()))
    due = (
        select(Subscription.merchant_id)
        .where(
            Subscription.expiration_processed_at.is_(None),
            Subscription.expires_at <= now,
        )
        .order_by(Subscription.expires_at, Subscription.id)
        .limit(32)
    )
    merchants = list(
        await db.scalars(
            select(Merchant.id)
            .where(Merchant.id.in_(due))
            .order_by(Merchant.id)
            .with_for_update(skip_locked=True)
        )
    )
    if not merchants:
        return 0
    # Recheck after claiming merchants. Queue one refresh even when several boundaries passed while offline.
    processed = (
        update(Subscription)
        .where(
            Subscription.merchant_id.in_(merchants),
            Subscription.expiration_processed_at.is_(None),
            Subscription.expires_at <= now,
        )
        .values(expiration_processed_at=now)
        .returning(Subscription.merchant_id)
        .cte("processed_subscriptions")
    )
    tenants = select(processed.c.merchant_id).distinct().subquery()
    rows = await db.execute(
        select(*_wallet_work(tenants.c.merchant_id, status_changed=True)).select_from(
            tenants
        )
    )
    return len(rows.all())


async def run_expirations(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            async with SessionLocal.begin() as db:
                changed = await process_expirations(db)
            if changed:
                continue
        except (SQLAlchemyError, OSError) as exc:
            log_event(
                logging.WARNING,
                "subscription_expiration_poll_failed",
                error=type(exc).__name__,
            )
        try:
            await asyncio.wait_for(stop.wait(), timeout=15)
        except TimeoutError:
            pass

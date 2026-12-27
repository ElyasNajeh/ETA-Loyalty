from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.branches.model import Branch
from app.features.merchants.model import Merchant


async def lock_merchant(
    db: AsyncSession, merchant_id: UUID, *, exclusive: bool, active_only: bool
) -> Merchant:
    query = select(Merchant).where(Merchant.id == merchant_id)
    if active_only:
        query = query.where(Merchant.is_active.is_(True))
    merchant = await db.scalar(query.with_for_update(read=not exclusive))
    if merchant is None:
        raise HTTPException(404, "Merchant not found.")
    return merchant


async def lock_active_scope(
    db: AsyncSession, merchant_id: UUID | None, branch_id: UUID | None
) -> bool:
    # Always lock merchant, then branch, before the user's row and sessions.
    if merchant_id is None:
        return branch_id is None
    merchant = await db.scalar(
        select(Merchant.id)
        .where(
            Merchant.id == merchant_id,
            Merchant.is_active.is_(True),
        )
        .with_for_update(read=True)
    )
    if merchant is None:
        return False
    if branch_id is None:
        return True
    return (
        await db.scalar(
            select(Branch.id)
            .where(
                Branch.merchant_id == merchant_id,
                Branch.id == branch_id,
                Branch.is_active.is_(True),
            )
            .with_for_update(read=True)
        )
        is not None
    )

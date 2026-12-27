from secrets import token_hex
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.features.wallet.model import ACTIVE_JOBS, GoogleClass, WalletJob


async def ensure_google_class(
    db: AsyncSession, merchant: UUID, branch: UUID | None
) -> UUID:
    query = select(GoogleClass.id).where(
        GoogleClass.merchant_id == merchant,
        GoogleClass.branch_id.is_not_distinct_from(branch),
    )
    target = await db.scalar(query)
    if target is not None:
        return target
    target = await db.scalar(
        insert(GoogleClass)
        .values(
            merchant_id=merchant,
            branch_id=branch,
            class_id=f"{settings.GOOGLE_WALLET_ISSUER_ID}.class-{token_hex(16)}",
        )
        .on_conflict_do_nothing(constraint="uq_google_classes_scope")
        .returning(GoogleClass.id)
    )
    if target is None:
        return (await db.scalars(query)).one()
    await db.execute(
        insert(WalletJob)
        .values(
            merchant_id=merchant,
            google_class_id=target,
        )
        .on_conflict_do_nothing(
            index_elements=[WalletJob.google_class_id],
            index_where=text(ACTIVE_JOBS + " AND google_class_id IS NOT NULL"),
        )
    )
    return target

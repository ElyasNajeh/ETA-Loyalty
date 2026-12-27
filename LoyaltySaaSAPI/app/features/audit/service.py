from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.features.audit.model import AuditLog


def record(
    db: AsyncSession,
    *,
    actor_user_id: UUID | None,
    merchant_id: UUID | None,
    branch_id: UUID | None,
    action: str,
    entity_type: str,
    entity_id: UUID,
    details: dict[str, Any],
) -> None:
    # Callers provide an explicit event payload and commit it with the audited operation.
    db.add(
        AuditLog(
            actor_user_id=actor_user_id,
            merchant_id=merchant_id,
            branch_id=branch_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details=details,
        )
    )

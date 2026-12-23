from collections.abc import Collection, Mapping
from typing import Any, TypeVar

from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import Base

Model = TypeVar("Model", bound=Base)


async def create(db: AsyncSession, instance: Model) -> Model:
    db.add(instance)
    await db.flush()
    return instance


async def update(
    db: AsyncSession,
    instance: Model,
    values: Mapping[str, Any],
    *,
    allowed_fields: Collection[str],
) -> Model:
    for field, value in values.items():
        if field in allowed_fields:
            setattr(instance, field, value)

    if db.is_modified(instance):
        await db.flush()
        expired_fields = inspect(instance).expired_attributes
        if expired_fields:
            await db.refresh(instance, attribute_names=expired_fields)

    return instance

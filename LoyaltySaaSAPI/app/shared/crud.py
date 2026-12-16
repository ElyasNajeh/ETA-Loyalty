from collections.abc import Collection, Mapping, Sequence
from typing import Any, TypeVar

from sqlalchemy import inspect, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.db.db import Base

Model = TypeVar("Model", bound=Base)


async def get_all(
    db: AsyncSession,
    model: type[Model],
    *,
    order_by: InstrumentedAttribute[Any],
) -> Sequence[Model]:
    return (await db.scalars(select(model).order_by(order_by))).all()


async def get_by_id(db: AsyncSession, model: type[Model], id: int) -> Model | None:
    return await db.get(model, id)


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


async def delete(db: AsyncSession, instance: Base) -> None:
    await db.delete(instance)

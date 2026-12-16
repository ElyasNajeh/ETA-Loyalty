from typing import Any, Generic, TypeVar

from pydantic import BaseModel
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

Item = TypeVar("Item", bound=BaseModel)


class PaginatedResponse(BaseModel, Generic[Item]):
    items: list[Item]
    total: int
    page: int
    page_size: int
    total_pages: int


async def paginate(
    db: AsyncSession,
    statement: Select[Any],
    item_model: type[Item],
    *,
    page: int,
    page_size: int,
    use_mappings: bool = False,
    count_source: Select[Any] | None = None,
) -> PaginatedResponse[Item]:
    count_query = statement if count_source is None else count_source
    total = await db.scalar(
        select(func.count()).select_from(count_query.order_by(None).subquery())
    ) or 0
    offset = (page - 1) * page_size
    items: list[Item] = []
    if offset < total:
        result = await db.execute(statement.offset(offset).limit(page_size))
        rows = result.mappings() if use_mappings else result.scalars()
        items = [item_model.model_validate(row) for row in rows]
    return PaginatedResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=(total + page_size - 1) // page_size,
    )

from typing import Annotated, Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.shared.fields import Search

Page = Annotated[int, Field(gt=0, le=2_147_483_647)]
PageSize = Annotated[int, Field(gt=0, le=100)]


class ListFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    search: Search | None = None
    is_active: bool | None = None
    page: Page = 1
    page_size: PageSize = 20
    sort_direction: Literal["asc", "desc"] = "asc"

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
) -> PaginatedResponse[Item]:
    total = await db.scalar(
        select(func.count()).select_from(statement.order_by(None).subquery())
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

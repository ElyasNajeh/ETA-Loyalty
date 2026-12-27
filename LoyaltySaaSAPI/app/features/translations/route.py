from typing import Annotated

from fastapi import APIRouter, Depends
from redis.asyncio import Redis

from app.core.providers import ProviderHTTP
from app.core.redis import get_redis
from app.db.database import DB
from app.features.auth.cookies import require_trusted_origin
from app.features.authorization.dependency import PlatformAdmin
from app.features.authorization.registry import RoleName
from app.features.authorization.staff import lock_role_session
from app.features.translations import service
from app.features.translations.schema import (
    TranslationAvailability,
    TranslationRequest,
    TranslationResult,
)

router = APIRouter(prefix="/translation-assistance", tags=["Translation assistance"])


@router.get("")
async def availability(admin: PlatformAdmin) -> TranslationAvailability:
    return TranslationAvailability(enabled=service.enabled())


@router.post(
    "",
    dependencies=[Depends(require_trusted_origin)],
    responses={
        409: {"description": "Identical request in progress"},
        429: {"description": "Quota reached"},
        503: {"description": "Translation unavailable"},
    },
)
async def translate(
    data: TranslationRequest,
    admin: PlatformAdmin,
    db: DB,
    redis: Annotated[Redis, Depends(get_redis)],
    client: ProviderHTTP,
) -> TranslationResult:
    if not service.enabled():
        raise service.unavailable()
    async with db.begin():
        await lock_role_session(db, admin.claims, RoleName.SUPER_ADMIN)
    return await service.translate_business_text(
        redis, client, str(admin.profile.id), data
    )

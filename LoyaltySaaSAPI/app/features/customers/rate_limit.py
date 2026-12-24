from ipaddress import ip_address
from typing import Annotated, Literal

from fastapi import Depends, Request
from redis.asyncio import Redis

from app.core.redis import get_redis, limit_request

_PUBLIC_LIMITS = {"enrollment_page": 60, "enrollment_submit": 12, "recovery_consume": 12, "wallet_session": 30}


def public_limit(operation: Literal["enrollment_page", "enrollment_submit", "recovery_consume", "wallet_session"]):
    async def check(request: Request, redis: Annotated[Redis, Depends(get_redis)]) -> None:
        try:
            address = str(ip_address(request.client.host)) if request.client else "unknown"
        except ValueError:
            address = "unknown"
        await limit_request(redis, operation, address, _PUBLIC_LIMITS[operation])

    return check

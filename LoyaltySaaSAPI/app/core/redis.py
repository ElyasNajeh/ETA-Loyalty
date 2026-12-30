from uuid import uuid4

from fastapi import HTTPException
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from starlette.requests import Request

from app.core.config import settings
from app.core.security import scoped_digest

_COUNTER_PREFIX = f"loyaltysaas:{settings.APP_ENV}:customers"
_COUNT = """
local count = redis.call('INCRBY', KEYS[1], ARGV[2])
if count == tonumber(ARGV[2]) then redis.call('PEXPIRE', KEYS[1], ARGV[1]) end
return {count, redis.call('PTTL', KEYS[1])}
"""


_ROLLING_BUDGET = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - 86400000)
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[1]) then
    local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')[2]
    return math.max(1, math.ceil((tonumber(oldest) + 86400000 - now) / 1000))
end
redis.call('ZADD', KEYS[1], now, ARGV[2])
redis.call('PEXPIRE', KEYS[1], 86400000)
return 0
"""


async def reserve_daily_slot(redis: Redis, key: str, limit: int) -> int:
    """Reserve before a provider call. Return seconds to wait if the rolling day is full."""
    return await redis.eval(_ROLLING_BUDGET, 1, key, limit, str(uuid4()))


def create_redis() -> Redis:
    return Redis.from_url(
        settings.REDIS_URL.get_secret_value(),
        socket_connect_timeout=2,
        socket_timeout=2,
        # Replaying a timed-out Lua call could count a failure twice.
        retry=Retry(NoBackoff(), 0),
    )


def get_redis(request: Request) -> Redis:
    return request.app.state.redis


async def limit_request(
    redis: Redis,
    operation: str,
    identifier: str,
    maximum: int,
    window_seconds: int = 60,
    *,
    cost: int = 1,
) -> None:
    key = f"{_COUNTER_PREFIX}:{operation}:{scoped_digest('loyalty/rate-key/v1', identifier.encode()).hex()}"
    try:
        count, remaining_ms = await redis.eval(
            _COUNT, 1, key, window_seconds * 1000, cost
        )
    except RedisError:
        raise HTTPException(503, "Service temporarily unavailable.") from None
    if count > maximum:
        raise HTTPException(
            429,
            "Too many requests.",
            headers={"Retry-After": str(max(1, (remaining_ms + 999) // 1000))},
        )

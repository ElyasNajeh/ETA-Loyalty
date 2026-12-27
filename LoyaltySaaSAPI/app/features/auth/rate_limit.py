import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import HTTPException, status
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import settings
from app.core.logging import log_event
from app.core.security import hash_token

_KEY_PREFIX = f"loyaltysaas:{settings.APP_ENV}:auth:login"

# KEYS are IP/account leases, failure counters, then block keys in the same order.
_LOGIN_SCRIPT = """
local action, owner = ARGV[1], ARGV[2]
local function retry_after()
    local ttl = math.max(redis.call('PTTL', KEYS[5]), redis.call('PTTL', KEYS[6]))
    if ttl >= 0 then return math.max(1, ttl) end
    return 0
end

if action == 'admit' then
    local retry = retry_after()
    if retry > 0 then return retry end
    if redis.call('EXISTS', KEYS[1], KEYS[2]) > 0 then return -1 end
    redis.call('PSETEX', KEYS[1], ARGV[3], owner)
    redis.call('PSETEX', KEYS[2], ARGV[3], owner)
    return 0
end

if action == 'release' then
    for i = 1, 2 do
        if redis.call('GET', KEYS[i]) == owner then redis.call('DEL', KEYS[i]) end
    end
    return 0
end

if redis.call('GET', KEYS[1]) ~= owner or redis.call('GET', KEYS[2]) ~= owner then
    return -1
end

if action == 'success' then
    redis.call('DEL', KEYS[4])
    return 0
end

for i = 1, 2 do
    local count = redis.call('INCR', KEYS[i + 2])
    local arg = 3 + (i - 1) * 3
    if count == 1 then redis.call('EXPIRE', KEYS[i + 2], ARGV[arg + 1]) end
    if count >= tonumber(ARGV[arg]) then
        redis.call('SETEX', KEYS[i + 4], ARGV[arg + 2], count)
        redis.call('DEL', KEYS[i + 2])
    end
end
return retry_after()
"""


def _unavailable() -> HTTPException:
    return HTTPException(
        status.HTTP_503_SERVICE_UNAVAILABLE, "Login is temporarily unavailable."
    )


def _check_block(retry_ms: int) -> None:
    if retry_ms > 0:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many login attempts.",
            headers={"Retry-After": str((retry_ms + 999) // 1000)},
        )


@asynccontextmanager
async def login_slot(
    redis: Redis,
    ip: str,
    username: str,
    *,
    password_change: bool = False,
) -> AsyncIterator[Callable[[bool], Awaitable[None]]]:
    prefix = f"{_KEY_PREFIX}:password-change" if password_change else _KEY_PREFIX
    ip_key = f"{prefix}:ip:{hash_token(ip)}"
    account_key = f"{prefix}:account:{hash_token(username)}"
    keys = [
        f"{prefix}:{suffix}"
        for suffix in ("lease", "failures", "block")
        for prefix in (ip_key, account_key)
    ]
    owner = uuid4().hex

    async def run(action: str, *arguments: int) -> int:
        try:
            return await redis.eval(
                _LOGIN_SCRIPT, len(keys), *keys, action, owner, *arguments
            )
        except RedisError:
            log_event(
                logging.ERROR,
                "auth_rate_limit_dependency_failed",
                dependency="redis",
                operation=action,
            )
            raise _unavailable() from None

    async def finish(success: bool) -> None:
        result = await run(
            "success" if success else "failure",
            settings.LOGIN_IP_MAX_ATTEMPTS,
            settings.LOGIN_IP_WINDOW_SECONDS,
            settings.LOGIN_IP_BLOCK_SECONDS,
            settings.LOGIN_ACCOUNT_MAX_ATTEMPTS,
            settings.LOGIN_ACCOUNT_WINDOW_SECONDS,
            settings.LOGIN_ACCOUNT_BLOCK_SECONDS,
        )
        if result < 0:
            raise _unavailable()
        _check_block(result)

    deadline = asyncio.get_running_loop().time() + 65
    while (result := await run("admit", 60_000)) < 0:
        if asyncio.get_running_loop().time() >= deadline:
            raise _unavailable()
        await asyncio.sleep(0.05)
    _check_block(result)

    try:
        yield finish
    finally:
        try:
            await run("release")
        except HTTPException:
            # A lost lease expires automatically, and release cannot delete a new owner's lease.
            pass

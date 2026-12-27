import asyncio

import pytest

from app.core.config import settings
from app.features.auth import rate_limit


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize("dimension", ["ip", "account"])
async def test_redis_limits_and_expiration(redis, monkeypatch, dimension):
    assert await redis.ping()
    for axis in ("IP", "ACCOUNT"):
        monkeypatch.setattr(
            settings,
            f"LOGIN_{axis}_MAX_ATTEMPTS",
            1 if axis.lower() == dimension else 10,
        )
        monkeypatch.setattr(settings, f"LOGIN_{axis}_BLOCK_SECONDS", 1)
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as blocked:
        async with rate_limit.login_slot(redis, "ip1", "account1") as finish:
            await finish(False)
    assert blocked.value.status_code == 429
    ip = "ip1" if dimension == "ip" else "ip2"
    account = "account1" if dimension == "account" else "account2"
    with pytest.raises(HTTPException) as rejected:
        async with rate_limit.login_slot(redis, ip, account):
            pytest.fail("blocked login entered rate-limit slot")
    assert rejected.value.headers == {"Retry-After": "1"}
    await asyncio.sleep(1.05)
    async with rate_limit.login_slot(redis, ip, account) as finish:
        await finish(True)


@pytest.mark.asyncio
async def test_redis_fails_closed():
    from unittest.mock import AsyncMock

    from fastapi import HTTPException
    from redis.exceptions import ConnectionError

    client = AsyncMock()
    client.eval.side_effect = ConnectionError("synthetic disconnect")
    with pytest.raises(HTTPException) as unavailable:
        async with rate_limit.login_slot(client, "ip", "account"):
            pytest.fail("login entered without Redis")
    assert unavailable.value.status_code == 503

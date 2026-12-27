import asyncio
from datetime import datetime, timezone
from pathlib import Path

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.db.database import SessionLocal

HEARTBEAT_FILE = Path("/tmp/eta-wallet-worker-heartbeat")
HEARTBEAT_TTL = 45


def heartbeat_key() -> str:
    return f"loyaltysaas:wallet:{settings.APP_ENV}:heartbeat"


async def publish_heartbeat(redis: Redis, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            async with asyncio.timeout(4):
                async with SessionLocal() as db:
                    await db.execute(text("SELECT 1"))
                timestamp = datetime.now(timezone.utc)
                await redis.set(
                    heartbeat_key(), timestamp.isoformat(), ex=HEARTBEAT_TTL
                )
                HEARTBEAT_FILE.touch()
        except (OSError, RedisError, SQLAlchemyError, TimeoutError):
            pass
        try:
            await asyncio.wait_for(stop.wait(), timeout=10)
        except TimeoutError:
            pass

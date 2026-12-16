import asyncio
from datetime import datetime, timezone
from hashlib import sha256
from typing import Literal
from uuid import uuid4

import bcrypt
import jwt

from app.core.config import settings

TokenType = Literal["access", "refresh", "password-change"]


def _hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


async def hash_password(password: str) -> str:
    return await asyncio.to_thread(_hash_password, password)


async def verify_password(password: str, hashed_password: str) -> bool:
    encoded = password.encode("utf-8")
    too_long = len(encoded) > 72
    try:
        matches = await asyncio.to_thread(
            bcrypt.checkpw, b"" if too_long else encoded, hashed_password.encode("utf-8")
        )
    except ValueError:
        return False
    return matches and not too_long


def create_token(
    admin_id: int,
    session_id: int,
    expires_at: datetime,
    token_type: TokenType,
) -> str:
    now = datetime.now(timezone.utc)
    claims = {
        "sub": str(admin_id),
        "sid": str(session_id),
        "exp": expires_at,
        "iat": now,
        "jti": str(uuid4()),
        "token_type": token_type,
    }
    return jwt.encode(
        claims,
        settings.SECRET_KEY.get_secret_value(),
        algorithm=settings.ALGORITHM,
    )


def hash_token(token: str) -> str:
    return sha256(token.encode("utf-8")).hexdigest()


def verify_token(
    token: str, expected_token_type: TokenType
) -> tuple[int, int] | None:
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY.get_secret_value(),
            algorithms=[settings.ALGORITHM],
            options={"require": ["exp", "sub", "jti"]},
        )
    except (jwt.InvalidTokenError, TypeError, ValueError, OverflowError):
        return None

    if (
        payload.get("token_type") != expected_token_type
        or type(payload["exp"]) is not int
        or payload["exp"] <= int(datetime.now(timezone.utc).timestamp())
        or not payload["jti"]
    ):
        return None

    ids = payload["sub"], payload.get("sid")
    if any(
        not isinstance(value, str)
        or not value.isascii()
        or not value.isdecimal()
        or len(value) > 10
        or not 0 < int(value) <= 2_147_483_647
        for value in ids
    ):
        return None
    return int(ids[0]), int(ids[1])

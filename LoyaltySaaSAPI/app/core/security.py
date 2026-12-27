from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from hmac import digest
from typing import Literal
from uuid import UUID, uuid4

import jwt
from anyio import CapacityLimiter, to_thread
from argon2 import Parameters, PasswordHasher, Type, extract_parameters
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import settings

TokenType = Literal["access", "refresh"]
_password_hasher = PasswordHasher(
    type=Type.ID, memory_cost=65536, time_cost=3, parallelism=2
)
_password_slots = CapacityLimiter(4)


@dataclass(frozen=True)
class TokenClaims:
    user_id: UUID
    session_id: UUID
    refresh_generation: int | None = None


def _argon2id_parameters(hashed_password: str) -> Parameters | None:
    try:
        params = extract_parameters(hashed_password)
    except (InvalidHashError, ValueError):
        return None
    if (
        params.type != Type.ID
        or params.version != 19
        or not 8 <= params.memory_cost <= 131072
        or not 1 <= params.time_cost <= 6
        or not 1 <= params.parallelism <= 4
    ):
        return None
    return params


async def hash_password(password: str) -> str:
    return await to_thread.run_sync(
        _password_hasher.hash, password, limiter=_password_slots
    )


async def verify_password(password: str, hashed_password: str) -> bool:
    if _argon2id_parameters(hashed_password) is None:
        return False
    try:
        return await to_thread.run_sync(
            _password_hasher.verify, hashed_password, password, limiter=_password_slots
        )
    except (VerificationError, InvalidHashError, ValueError):
        return False


def password_needs_rehash(hashed_password: str) -> bool:
    return _argon2id_parameters(
        hashed_password
    ) is not None and _password_hasher.check_needs_rehash(hashed_password)


def create_token(
    user_id: UUID,
    session_id: UUID,
    expires_at: datetime,
    token_type: TokenType,
    *,
    refresh_generation: int | None = None,
) -> str:
    now = datetime.now(timezone.utc)
    claims = {
        "sub": str(user_id),
        "session_id": str(session_id),
        "exp": expires_at,
        "iat": now,
        "jti": str(uuid4()),
        "token_type": token_type,
    }
    if token_type == "refresh":
        if refresh_generation is None:
            raise ValueError("Refresh tokens require a rotation generation.")
        claims["generation"] = refresh_generation
    if settings.JWT_ISSUER:
        claims["iss"] = settings.JWT_ISSUER
    if settings.JWT_AUDIENCE:
        claims["aud"] = settings.JWT_AUDIENCE
    return jwt.encode(
        claims,
        settings.SECRET_KEY.get_secret_value(),
        algorithm=settings.ALGORITHM,
    )


def hash_token(token: str) -> str:
    return sha256(token.encode("utf-8")).hexdigest()


def scoped_digest(label: str, value: bytes) -> bytes:
    secret = settings.SECRET_KEY.get_secret_value().encode()
    return digest(secret, label.encode() + b"\0" + value, "sha256")


def verify_token(token: str, expected_token_type: TokenType) -> TokenClaims | None:
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY.get_secret_value(),
            algorithms=[settings.ALGORITHM],
            issuer=settings.JWT_ISSUER,
            audience=settings.JWT_AUDIENCE,
            options={
                "require": ["exp", "iat", "sub", "session_id", "jti", "token_type"],
                "strict_aud": True,
            },
        )
    except (jwt.InvalidTokenError, TypeError, ValueError, OverflowError):
        return None

    if (
        payload.get("token_type") != expected_token_type
        or type(payload["exp"]) is not int
        or type(payload["iat"]) is not int
        or payload["iat"] >= payload["exp"]
        or payload["exp"] <= int(datetime.now(timezone.utc).timestamp())
        or not isinstance(payload["jti"], str)
        or not isinstance(payload["session_id"], str)
    ):
        return None

    try:
        user_id = UUID(payload["sub"])
        session_id = UUID(payload["session_id"])
        token_id = UUID(payload["jti"])
    except (ValueError, AttributeError, TypeError):
        return None
    if not user_id.int or not session_id.int or token_id.version != 4:
        return None
    generation = payload.get("generation")
    if expected_token_type == "refresh":
        if type(generation) is not int or not 0 <= generation < 2**63 - 1:
            return None
    elif "generation" in payload:
        return None
    return TokenClaims(user_id, session_id, generation)

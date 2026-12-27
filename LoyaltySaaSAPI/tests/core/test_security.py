from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
import pytest
from argon2 import PasswordHasher

from app.core.config import settings
from app.core.security import (
    TokenClaims,
    create_token,
    hash_password,
    password_needs_rehash,
    verify_password,
    verify_token,
)


@pytest.mark.asyncio
async def test_argon2id_verify_and_detect_rehash():
    password = "é" * 80
    encoded = await hash_password(password)
    assert encoded.startswith("$argon2id$")
    assert await verify_password(password, encoded)
    assert not await verify_password("incorrect", encoded)
    assert not password_needs_rehash(encoded)
    assert not await verify_password(password, "malformed")
    assert not await verify_password(
        password, "$argon2id$v=19$m=999999,t=3,p=2$invalid$invalid"
    )
    assert not password_needs_rehash("malformed")
    older = PasswordHasher(memory_cost=8192, time_cost=2, parallelism=1).hash(password)
    assert await verify_password(password, older)
    assert password_needs_rehash(older)


def test_jwt_type_and_expiration():
    now = datetime.now(timezone.utc)
    user_id, session_id = uuid4(), uuid4()
    access = create_token(user_id, session_id, now + timedelta(minutes=1), "access")
    assert verify_token(access, "access") == TokenClaims(user_id, session_id)
    assert verify_token(access, "refresh") is None
    assert verify_token(access + "invalid", "access") is None
    expired = create_token(
        user_id, session_id, now - timedelta(minutes=1), "refresh", refresh_generation=0
    )
    assert verify_token(expired, "refresh") is None


def test_jwt_rejects_missing_claim_and_wrong_audience(monkeypatch):
    monkeypatch.setattr(settings, "JWT_ISSUER", "loyalty-test")
    monkeypatch.setattr(settings, "JWT_AUDIENCE", "platform-test")
    user_id, session_id = uuid4(), uuid4()
    access = create_token(
        user_id, session_id, datetime.now(timezone.utc) + timedelta(minutes=1), "access"
    )
    assert verify_token(access, "access") == TokenClaims(user_id, session_id)
    payload = jwt.decode(
        access,
        settings.SECRET_KEY.get_secret_value(),
        algorithms=[settings.ALGORITHM],
        audience=settings.JWT_AUDIENCE,
    )
    del payload["session_id"]
    incomplete = jwt.encode(
        payload, settings.SECRET_KEY.get_secret_value(), algorithm=settings.ALGORITHM
    )
    assert verify_token(incomplete, "access") is None
    monkeypatch.setattr(settings, "JWT_AUDIENCE", "other-client")
    assert verify_token(access, "access") is None

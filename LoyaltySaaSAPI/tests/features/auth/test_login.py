from sqlalchemy import select
import pytest

from app.core.config import settings
from app.core.security import password_needs_rehash
from app.features.auth.model import AuthSession
from app.features.users.model import User

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_username_login_safe_profile_cookies_and_rehash(
    browser, factory, make_user, login, sample_hash
):
    user = await make_user("Élodie")
    async with browser() as client:
        assert (await client.get("/health/ready")).status_code == 200
        response = await login(client, " ÉLODIE ")
        assert response.status_code == 200, response.text
        profile = response.json()
        assert profile["id"] == str(user.id)
        assert profile["username"] == "élodie"
        assert profile["role"] == "EMPLOYEE" and profile["permissions"] == []
        assert (
            not {"access_token", "refresh_token", "password_hash", "refresh_token_hash"}
            & profile.keys()
        )
        access, refresh = response.headers.get_list("set-cookie")
        assert "Path=/api/v1;" in access and "HttpOnly" in access
        assert "Path=/api/v1/auth;" in refresh and "HttpOnly" in refresh
        assert (await client.get("/api/v1/auth/me")).json() == profile
    async with factory() as db:
        password_hash = await db.scalar(
            select(User.password_hash).where(User.id == user.id)
        )
        session = await db.scalar(
            select(AuthSession).where(AuthSession.user_id == user.id)
        )
        assert session is not None and len(session.refresh_token_hash) == 64
        assert session.last_used_at.tzinfo is not None
    assert password_hash != sample_hash and not password_needs_rehash(password_hash)


async def test_login_rejections_are_indistinguishable(browser, make_user, login):
    active = await make_user("active")
    await make_user("disabled", active=False)
    async with browser() as client:
        for username, password in (
            ("active", "wrong password"),
            ("unknown", "initial test password"),
            (active.email, "initial test password"),
            ("DISABLED", "initial test password"),
        ):
            response = await login(client, username, password)
            assert response.status_code == 401
            assert response.json() == {
                "detail": "Invalid username or password.",
                "message": "Invalid username or password.",
                "code": "INVALID_CREDENTIALS",
                "request_id": response.headers["x-request-id"],
            }
            assert "set-cookie" not in response.headers
        client.headers.pop("Origin")
        assert (await login(client, "active")).status_code == 403


async def test_normalization_applies_to_account_rate_limit(
    browser, make_user, login, monkeypatch
):
    await make_user("Élodie")
    monkeypatch.setattr(settings, "LOGIN_ACCOUNT_MAX_ATTEMPTS", 1)
    async with browser() as client:
        assert (await login(client, "ÉLODIE", "invalid")).status_code == 429
        assert (await login(client, " e\u0301lodie ")).status_code == 429

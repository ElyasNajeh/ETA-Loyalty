import logging
import re
from asyncio import get_running_loop
from io import StringIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.exc import OperationalError

from app.core.config import settings
from app.db.database import get_db
from app.core.logging import _EventFormatter, log_async_failure
from app.core.redis import get_redis
from app.features.auth.dependency import get_active_user
from app.features.authorization.registry import RoleName
from app.main import app

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def client():
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://localhost",
            headers={"Origin": settings.cors_origins[0]},
        ) as api:
            yield api
    app.dependency_overrides.clear()


async def test_routes_request_ids_and_error_contract(client):
    response = await client.get("/health/live", headers={"X-Request-ID": "untrusted"})
    assert response.json() == {"status": "ok"}
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["X-Request-ID"])
    assert response.headers["Cache-Control"] == "no-store"
    assert (await client.get("/auth/me")).status_code == 404
    assert (await client.get("/api/v1/admins")).status_code == 404
    response = await client.get("/api/v1/auth/me")
    assert response.status_code == 401 and "detail" in response.json()
    spec = app.openapi()
    assert "/api/v1/merchant-owners" in spec["paths"]
    schemes = spec["components"]["securitySchemes"]
    assert schemes["AccessCookie"]["name"] == "access_token"
    assert schemes["RefreshCookie"]["name"] == "refresh_token"
    assert spec["paths"]["/api/v1/auth/me"]["get"]["security"] == [{"AccessCookie": []}]
    assert spec["paths"]["/api/v1/auth/refresh"]["post"]["security"] == [
        {"RefreshCookie": []}
    ]
    assert {} in spec["paths"]["/api/v1/auth/logout"]["post"]["security"]


async def test_redacts_sensitive_validation_inputs(client):
    response = await client.post(
        "/api/v1/auth/login",
        json={
            "username": "valid",
            "password": ["sensitive-input"],
            "sensitive-field-name": "sensitive-value",
        },
    )
    assert response.status_code == 422
    assert "sensitive" not in response.text
    assert all(
        set(error) == {"loc", "msg", "type"} for error in response.json()["detail"]
    )


async def test_redacts_invalid_working_hours_keys_from_all_error_locations(client):
    app.dependency_overrides[get_active_user] = lambda: SimpleNamespace(
        profile=SimpleNamespace(role=RoleName.SUPER_ADMIN),
    )
    response = await client.post(
        "/api/v1/merchants/2265e5e2-4508-4a18-a39e-8b8e8deeb761/branches",
        json={
            "name_ar": "اسم تجريبي",
            "name_en": "Test branch",
            "address_ar": "شارع الاختبار",
            "address_en": "Test address",
            "working_hours": {
                "private-calendar-key": [{"opens": "invalid", "closes": "18:00"}]
            },
        },
    )
    assert response.status_code == 422
    assert "private-calendar-key" not in response.text
    assert all(
        error["loc"] == ["body", "working_hours"] for error in response.json()["detail"]
    )


async def test_unexpected_errors_are_sanitized(client):
    async def unavailable():
        raise RuntimeError("private-error-detail")

    app.dependency_overrides[get_db] = unavailable
    response = await client.get("/health/ready")
    assert response.status_code == 500
    assert response.json() == {
        "detail": "An unexpected error occurred.",
        "message": "An unexpected error occurred.",
        "code": "INTERNAL_SERVER_ERROR",
        "request_id": response.headers["x-request-id"],
    }
    assert "X-Request-ID" in response.headers


async def test_lifespan_sanitizes_background_failures_and_restores_handler(monkeypatch):
    output = StringIO()
    handler = logging.StreamHandler(output)
    handler.setFormatter(_EventFormatter())
    monkeypatch.setattr(logging.getLogger("app"), "handlers", [handler])
    loop = get_running_loop()
    previous = loop.get_exception_handler()
    async with app.router.lifespan_context(app):
        assert loop.get_exception_handler() is log_async_failure
        loop.call_exception_handler(
            {
                "message": "private-background-message",
                "exception": OSError("private-connection-detail"),
            }
        )
    assert loop.get_exception_handler() is previous
    assert "async_operation_failed" in output.getvalue()
    assert "private-" not in output.getvalue()


async def test_validation_and_body_limit(client):
    app.dependency_overrides[get_active_user] = lambda: SimpleNamespace(
        profile=SimpleNamespace(role=RoleName.SUPER_ADMIN),
    )
    for query in (
        "page=0",
        "page_size=101",
        "sort_by=password_hash",
        "unknown=value",
        "search=%00",
    ):
        assert (await client.get(f"/api/v1/merchant-owners?{query}")).status_code == 422
    response = await client.post("/api/v1/auth/login", content=b"x" * 65537)
    assert response.status_code == 413
    assert "X-Request-ID" in response.headers

    async def oversized_body():
        yield b"[" + b" " * 32768
        yield b" " * 32768 + b"]"

    response = await client.post(
        "/api/v1/auth/login",
        content=oversized_body(),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413


async def test_login_returns_503_when_redis_cannot_enforce_limits(client):
    redis = AsyncMock()
    redis.eval.side_effect = RedisConnectionError("private-redis-detail")
    app.dependency_overrides[get_redis] = lambda: redis
    response = await client.post(
        "/api/v1/auth/login", json={"username": "member", "password": "valid format"}
    )
    assert response.status_code == 503
    assert response.json() == {
        "detail": "Login is temporarily unavailable.",
        "message": "Login is temporarily unavailable.",
        "code": "SERVICE_UNAVAILABLE",
        "request_id": response.headers["x-request-id"],
    }


@pytest.mark.parametrize("failure", [None, "db", "redis"])
async def test_readiness_failures(client, failure):
    db = AsyncMock()
    db.begin = MagicMock()
    redis = AsyncMock()
    if failure == "db":
        db.execute.side_effect = OperationalError(
            None, None, OSError("private-connection-detail")
        )
    elif failure == "redis":
        redis.ping.side_effect = RedisConnectionError("private-connection-detail")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_redis] = lambda: redis
    response = await client.get("/health/ready")
    assert response.status_code == (503 if failure else 200)
    assert "private-connection-detail" not in response.text
    assert (await client.get("/health/live")).status_code == 200

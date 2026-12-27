import asyncio
import json
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import settings
from app.core.errors import APIError
from app.core.providers import get_provider_http
from app.features.auth import brevo
from app.features.auth import email_change as email_change_module
from app.features.authorization.registry import RoleName
from app.features.translations.schema import TranslationRequest
from app.features.translations import service

pytestmark = pytest.mark.asyncio
TRANSLATION = "/api/v1/translation-assistance"
EMAIL = "/api/v1/auth/me/email-verification"


@pytest.mark.parametrize(
    "status,outcome",
    [(201, "accepted"), (429, "rejected"), (500, "uncertain"), (None, "uncertain")],
)
async def test_brevo_posts_localized_alternatives_once(monkeypatch, status, outcome):
    monkeypatch.setattr(settings, "BREVO_API_KEY", SecretStr("fixture-only"))
    monkeypatch.setattr(settings, "BREVO_SENDER_EMAIL", "sender@example.com")
    monkeypatch.setattr(settings, "BREVO_LOGO_URL", "https://example.com/eta-email.png")
    attempts = 0

    def send(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        assert request.method == "POST" and str(request.url) == brevo.BREVO_EMAIL_URL
        assert request.headers["api-key"] == "fixture-only"
        body = json.loads(request.content)
        assert body["to"] == [{"email": "target@example.com"}]
        assert 'lang="ar" dir="rtl"' in body["htmlContent"]
        assert "https://example.com/eta-email.png" in body["htmlContent"]
        assert "000042" in body["textContent"] and "000042" in body["htmlContent"]
        if status is None:
            raise httpx.ReadTimeout("synthetic timeout")
        return httpx.Response(status)

    async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as client:
        assert (
            await brevo.send_code(client, "target@example.com", "000042", "ar")
            == outcome
        )
    assert attempts == 1


@pytest.mark.integration
async def test_email_provider_quota_and_ambiguous_response(
    browser, make_user, login, redis, monkeypatch
):
    first = await make_user("email-budget-first", role=RoleName.SUPER_ADMIN)
    second = await make_user("email-budget-second", role=RoleName.SUPER_ADMIN)
    monkeypatch.setattr(settings, "BREVO_DAILY_LIMIT", 1)
    namespace = f"verification-{uuid4().hex}"
    monkeypatch.setattr(settings, "APP_ENV", namespace)
    monkeypatch.setattr(brevo, "configured", lambda: True)
    monkeypatch.setattr(email_change_module, "randbelow", lambda upper: 42)

    async def uncertain(*args):
        return "uncertain"

    monkeypatch.setattr(brevo, "send_code", uncertain)
    try:
        async with browser() as left, browser() as right:
            assert (await login(left, first.username)).status_code == 200
            assert (await login(right, second.username)).status_code == 200
            accepted = await left.post(
                EMAIL, json={"email": "pending@example.com", "language": "en"}
            )
            assert (
                accepted.status_code == 202
                and accepted.json()["delivery"] == "uncertain"
            )
            assert (
                await left.post(
                    f"{EMAIL}/verify",
                    json={
                        "email": "pending@example.com",
                        "challenge_id": accepted.json()["challenge_id"],
                        "code": "000042",
                    },
                )
            ).status_code == 200
            limited = await right.post(
                EMAIL, json={"email": "limited@example.com", "language": "en"}
            )
            assert (
                limited.status_code == 429
                and limited.json()["code"] == "EMAIL_SEND_LIMIT"
            )
            assert int(limited.headers["retry-after"]) > 0
    finally:
        await redis.delete(f"loyaltysaas:{namespace}:brevo:email-budget")


@pytest.mark.parametrize(
    "text",
    ["", "private@example.com", "Call +970 555 1234", "token: test", "a\nb", "س" * 251],
)
async def test_translation_rejects_invalid_or_private_segments(text):
    with pytest.raises(ValidationError):
        TranslationRequest(
            field="merchant_description", source="ar", text=text, public_content=True
        )


@pytest.mark.parametrize(
    "status,body,code",
    [
        (200, b"not JSON", "TRANSLATION_UNAVAILABLE"),
        (
            200,
            b'{"responseStatus":200,"responseData":{"translatedText":null}}',
            "TRANSLATION_UNAVAILABLE",
        ),
        (429, b"{}", "TRANSLATION_LIMIT"),
        (200, b'{"responseStatus":"429","quotaFinished":true}', "TRANSLATION_LIMIT"),
        (503, b"{}", "TRANSLATION_UNAVAILABLE"),
    ],
)
async def test_translation_handles_provider_errors_without_exposing_payload(
    status, body, code
):
    request = TranslationRequest(
        field="merchant_name", source="en", text="Book Shop", public_content=True
    )
    provider = httpx.MockTransport(lambda _: httpx.Response(status, content=body))
    async with httpx.AsyncClient(transport=provider) as client:
        with pytest.raises(APIError) as failure:
            await service.suggest(client, request, None)
    assert failure.value.code == code


async def test_translation_requires_explicit_production_enablement(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "MYMEMORY_ENABLED", True)
    monkeypatch.setattr(settings, "MYMEMORY_ALLOW_PRODUCTION", False)
    assert not service.enabled()
    monkeypatch.setattr(settings, "MYMEMORY_ALLOW_PRODUCTION", True)
    assert service.enabled()


@pytest.mark.integration
async def test_translation_access_directions_deduplication_and_redis_quota(
    browser, make_user, login, monkeypatch
):
    from app.main import app

    monkeypatch.setattr(settings, "MYMEMORY_ENABLED", True)
    monkeypatch.setattr(settings, "MYMEMORY_USER_DAILY_BYTES", 18)
    monkeypatch.setattr(settings, "MYMEMORY_CONTACT_EMAIL", "eta@example.com")
    entered = asyncio.Event()
    release = asyncio.Event()
    directions = []

    async def translate(request: httpx.Request) -> httpx.Response:
        assert str(request.url.copy_with(query=None)) == service.PROVIDER_URL
        assert request.url.params["de"] == "eta@example.com"
        assert "ip" not in request.url.params
        direction = request.url.params["langpair"]
        directions.append(direction)
        if direction == "en|ar":
            entered.set()
            await release.wait()
        return httpx.Response(
            200,
            json={
                "responseStatus": 200,
                "responseData": {"translatedText": "Books &amp; art"},
            },
        )

    admin = await make_user("translation-admin", role=RoleName.SUPER_ADMIN)
    owner = await make_user("translation-owner", role=RoleName.MERCHANT_OWNER)
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(translate)) as provider,
        browser() as client,
        browser() as restricted,
    ):
        app.dependency_overrides[get_provider_http] = lambda: provider
        assert (await client.get(TRANSLATION)).status_code == 401
        assert (await login(client, admin.username)).status_code == 200
        assert (await login(restricted, owner.username)).status_code == 200
        assert (await restricted.get(TRANSLATION)).status_code == 403
        assert (await client.get(TRANSLATION)).json() == {"enabled": True}
        payload = {
            "field": "merchant_type",
            "source": "en",
            "text": "Shop",
            "public_content": True,
        }
        assert (
            await client.post(
                TRANSLATION, json=payload, headers={"Origin": "https://other.example"}
            )
        ).status_code == 403
        pending = asyncio.create_task(client.post(TRANSLATION, json=payload))
        try:
            await asyncio.wait_for(entered.wait(), 3)
            duplicate = await client.post(TRANSLATION, json=payload)
            assert (
                duplicate.status_code == 409
                and duplicate.json()["code"] == "TRANSLATION_PENDING"
            )
        finally:
            release.set()
            assert (await pending).json() == {"text": "Books & art"}
        assert (
            await client.post(
                TRANSLATION, json={**payload, "source": "ar", "text": "كتب"}
            )
        ).status_code == 200
        assert (
            await client.post(TRANSLATION, json={**payload, "text": "Lots of books"})
        ).status_code == 429
        assert directions == ["en|ar", "ar|en"]

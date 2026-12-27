import json
from asyncio import timeout
from html import unescape
from uuid import uuid4

import httpx
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import settings
from app.core.errors import APIError
from app.core.redis import limit_request
from app.core.security import scoped_digest
from app.features.translations.schema import (
    FIELD_LIMITS,
    PRIVATE_TEXT,
    TranslationRequest,
    TranslationResult,
)

PROVIDER_URL = "https://api.mymemory.translated.net/get"
_RELEASE = "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end"


def enabled() -> bool:
    return settings.MYMEMORY_ENABLED and (
        settings.APP_ENV != "production" or settings.MYMEMORY_ALLOW_PRODUCTION
    )


def unavailable() -> APIError:
    return APIError(
        503,
        "TRANSLATION_UNAVAILABLE",
        "A translation suggestion is temporarily unavailable.",
    )


async def suggest(
    client: httpx.AsyncClient, data: TranslationRequest, contact: str | None
) -> str:
    target = "en" if data.source == "ar" else "ar"
    params = {"q": data.text, "langpair": f"{data.source}|{target}"}
    if contact:
        params["de"] = contact
    try:
        async with (
            timeout(7),
            client.stream("GET", PROVIDER_URL, params=params) as response,
        ):
            if response.status_code == 429:
                raise APIError(
                    429, "TRANSLATION_LIMIT", "The translation quota has been reached."
                )
            if response.status_code != 200:
                raise unavailable()
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > 128_000:
                    raise unavailable()
        result = json.loads(body)
        if not isinstance(result, dict):
            raise unavailable()
        if result.get("quotaFinished") is True or result.get("responseStatus") in (
            429,
            "429",
        ):
            raise APIError(
                429, "TRANSLATION_LIMIT", "The translation quota has been reached."
            )
        data_body = result.get("responseData")
        if result.get("responseStatus") not in (200, "200") or not isinstance(
            data_body, dict
        ):
            raise unavailable()
        text = data_body.get("translatedText")
        if not isinstance(text, str):
            raise unavailable()
        text = unescape(text).strip()
        if (
            not text
            or len(text) > FIELD_LIMITS[data.field]
            or PRIVATE_TEXT.search(text)
            or any(ord(c) < 32 for c in text)
        ):
            raise unavailable()
        return text
    except (httpx.RequestError, TimeoutError, ValueError, RecursionError):
        raise unavailable() from None


async def translate_business_text(
    redis: Redis,
    client: httpx.AsyncClient,
    user: str,
    data: TranslationRequest,
) -> TranslationResult:
    digest = scoped_digest(
        "loyalty/translation-request/v1", f"{user}:{data.source}:{data.text}".encode()
    ).hex()
    key = f"loyaltysaas:{settings.APP_ENV}:translation:pending:{digest}"
    owner = str(uuid4())
    try:
        if not await redis.set(key, owner, ex=12, nx=True):
            raise APIError(
                409,
                "TRANSLATION_PENDING",
                "A translation for this text is already in progress.",
            )
    except RedisError:
        raise unavailable() from None
    try:
        contact = settings.MYMEMORY_CONTACT_EMAIL or settings.BREVO_SENDER_EMAIL
        cost = len(data.text.encode())
        await limit_request(
            redis,
            "translation:user",
            user,
            settings.MYMEMORY_USER_DAILY_BYTES,
            86400,
            cost=cost,
        )
        global_cap = min(settings.MYMEMORY_DAILY_BYTES, 50000 if contact else 5000)
        await limit_request(
            redis, "translation:global", "application", global_cap, 86400, cost=cost
        )
        return TranslationResult(text=await suggest(client, data, contact))
    finally:
        try:
            await redis.eval(_RELEASE, 1, key, owner)
        except RedisError:
            # The lease expires even if Redis becomes unavailable while releasing it.
            pass

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest
from cryptography.fernet import InvalidToken

from app.core.config import settings
from app.features.loyalty.model import EarningMode, LoyaltySettings, RoundingMode
from app.features.wallet.passkit import (
    PassContent,
    _metadata,
    apns_ssl_context,
    earning_rules,
    load_credentials,
)
from app.features.wallet.service import _conditional_headers
from app.features.wallet.worker import _apns_result, _send


@pytest.mark.parametrize(
    ("status", "payload", "error", "retry"),
    [
        (200, {}, None, None),
        (400, {"reason": "IdleTimeout"}, "APNS_IDLE_TIMEOUT", 0),
        (400, {"reason": "DeviceTokenNotForTopic"}, "APNS_REQUEST_REJECTED", None),
        (403, {"reason": "BadCertificate"}, "APNS_CREDENTIAL_REJECTED", None),
        (410, {"reason": "Unregistered"}, "APNS_INVALID_RESPONSE", None),
        (429, {"reason": "TooManyRequests"}, "APNS_RATE_LIMITED", 30),
        (503, {"reason": "ServiceUnavailable"}, "APNS_SERVER_ERROR", 900),
    ],
)
def test_apns_classification(status, payload, error, retry):
    result = _apns_result(
        httpx.Response(status, json=payload, headers={"Retry-After": "30"})
    )
    assert result.error == error and result.retry_after == retry and not result.invalid


def test_apns_bad_token_reports_timestamp_and_http_dates_are_safe():
    result = _apns_result(
        httpx.Response(
            410, json={"reason": "Unregistered", "timestamp": 1_760_000_000_000}
        )
    )
    assert result.invalid and result.invalid_since == datetime.fromtimestamp(
        1_760_000_000, timezone.utc
    )
    assert _apns_result(httpx.Response(400, json={"reason": "BadDeviceToken"})).invalid
    now = datetime.now(timezone.utc).replace(microsecond=0)
    headers, unchanged = _conditional_headers(now - timedelta(seconds=1), "")
    assert not unchanged
    assert _conditional_headers(now - timedelta(seconds=1), headers["Last-Modified"])[1]
    assert not _conditional_headers(now, headers["Last-Modified"])[1]
    future = now + timedelta(minutes=1)
    assert not _conditional_headers(
        future, _conditional_headers(future, "")[0]["Last-Modified"]
    )[1]


@pytest.mark.parametrize(
    ("mode", "description"),
    [
        (EarningMode.MANUAL, "Staff award points manually."),
        (EarningMode.VISIT_BASED, "Earn 2 points per qualifying visit."),
        (
            EarningMode.PURCHASE_BASED,
            "Earn 2 points per 3.25 USD spent. Points are rounded to the nearest point (half up).",
        ),
    ],
)
def test_pass_rule_descriptions_follow_authoritative_settings(mode, description):
    settings = LoyaltySettings(
        earning_mode=mode,
        points_per_rule=2,
        purchase_amount_per_rule=Decimal("3.2500"),
        currency="USD",
        minimum_purchase_amount=Decimal("2.0000"),
        maximum_points_per_transaction=7,
        rounding_mode=RoundingMode.ROUND,
    )
    assert (
        earning_rules(settings)
        == description + " Minimum purchase 2 USD. Up to 7 points per transaction."
    )


def test_certificate_identity_mismatch_and_token_replay_are_rejected(
    wallet_signer, monkeypatch
):
    credentials = wallet_signer.credentials
    assert apns_ssl_context(credentials).check_hostname
    token = "a" * 43
    ciphertext = credentials.encrypt_token("first", token)
    assert credentials.decrypt_token("first", ciphertext) == token
    with pytest.raises(InvalidToken):
        credentials.decrypt_token("second", ciphertext)
    monkeypatch.setattr(settings, "APPLE_TEAM_ID", "OTHERTEAM0")
    with pytest.raises(RuntimeError, match="credential validation failed"):
        load_credentials()


@pytest.mark.asyncio
@pytest.mark.parametrize("network_error", [httpx.ConnectError, httpx.ReadTimeout])
async def test_apns_transport_errors_are_retryable(network_error):
    async def unavailable(request):
        raise network_error("synthetic network error")

    async with httpx.AsyncClient(
        base_url="https://api.push.apple.com",
        transport=httpx.MockTransport(unavailable),
    ) as client:
        outcome = await _send(client, asyncio.Semaphore(1), "ab" * 32)
    assert outcome.error == "APNS_TRANSPORT_ERROR"
    assert outcome.retry_after == 0


def test_passkit_localizes_changes_to_the_real_balance_field(
    wallet_signer, monkeypatch
):
    credentials = wallet_signer.credentials
    serial = "a" * 32
    content = PassContent(
        serial=serial,
        encrypted_token=credentials.encrypt_token(serial, "b" * 43),
        merchant_name="Test Merchant",
        merchant_slug="test-merchant",
        merchant_phone=None,
        merchant_description=None,
        customer_name="Test Customer",
        points=10,
        loyalty_code="c" * 32,
        active=True,
        title="Loyalty card",
        background="#1E3A5F",
        foreground="#FFFFFF",
        label="#FFFFFF",
        earning_rules="",
        logo=None,
        strip=None,
    )
    translations = {"ar": {}, "en": {}}
    monkeypatch.setattr(settings, "APPLE_WALLET_BALANCE_NOTIFICATIONS", False)
    unchanged = _metadata(content, credentials, translations)["storeCard"][
        "headerFields"
    ][0]
    assert "changeMessage" not in unchanged
    monkeypatch.setattr(settings, "APPLE_WALLET_BALANCE_NOTIFICATIONS", True)
    updated = _metadata(replace(content, points=20), credentials, translations)[
        "storeCard"
    ]["headerFields"][0]
    assert updated["key"] == unchanged["key"] == "points"
    assert updated["value"] == 20
    assert all(
        values[updated["changeMessage"]].count("%@") == 1
        for values in translations.values()
    )
    inactive = _metadata(replace(content, active=False), credentials, translations)[
        "storeCard"
    ]["headerFields"][0]
    assert "changeMessage" not in inactive

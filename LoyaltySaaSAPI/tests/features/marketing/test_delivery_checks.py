from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.features.marketing.model import RecipientStatus
from app.features.marketing.observations import refresh_saved
from app.features.marketing.provider import send_message
from app.features.wallet.google import GoogleError


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "provider_result", ["busy", "wrong_class", "not_saved", "unavailable"]
)
async def test_audience_review_never_marks_unverified_cards_saved(provider_result):
    redis = Mock(set=AsyncMock(return_value=True))
    client = Mock(
        request=AsyncMock(
            return_value={"id": "object", "classId": "class", "state": "ACTIVE"}
        )
    )
    if provider_result == "busy":
        redis.set.side_effect = RedisError("Synthetic Redis outage")
    elif provider_result == "wrong_class":
        client.request.return_value.update(classId="other", hasUsers=True)
    elif provider_result == "unavailable":
        client.request.side_effect = GoogleError("GOOGLE_UNAVAILABLE", status=503)
    db = Mock(spec=AsyncSession)
    target = (uuid4(), "object", 123, "class", datetime.now(timezone.utc))
    assert not await refresh_saved(db, redis, client, uuid4(), [target])
    db.begin.assert_not_called()
    if provider_result == "busy":
        client.request.assert_not_awaited()
    else:
        client.request.assert_awaited_once_with("GET", "loyaltyObject/object")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("scenario", "status", "reason"),
    [
        ("missing", RecipientStatus.SKIPPED, "GOOGLE_OBJECT_MISSING"),
        ("wrong_class", RecipientStatus.FAILED, "GOOGLE_RESOURCE_MISMATCH"),
        ("quota", RecipientStatus.SKIPPED, "GOOGLE_NOTIFICATION_QUOTA"),
        ("uncertain", RecipientStatus.FAILED, "GOOGLE_OUTCOME_UNKNOWN"),
    ],
)
async def test_google_send_stops_before_post_when_preflight_blocks_it(
    monkeypatch, scenario, status, reason
):
    monkeypatch.setattr(settings, "GOOGLE_WALLET_ISSUER_ID", "123")
    object_id, class_id = f"123.object-{uuid4().hex}", f"123.class-{uuid4().hex}"
    client = Mock(
        request=AsyncMock(
            return_value={
                "id": object_id,
                "classId": class_id,
                "state": "ACTIVE",
                "hasUsers": True,
            }
        )
    )
    if scenario == "missing":
        client.request.side_effect = GoogleError("GOOGLE_NOT_FOUND", status=404)
    elif scenario == "wrong_class":
        client.request.return_value["classId"] = f"123.class-{uuid4().hex}"
    authorize = AsyncMock(return_value="GOOGLE_NOTIFICATION_QUOTA")
    outcome = await send_message(
        client,
        class_id=class_id,
        object_id=object_id,
        campaign_id=uuid4(),
        title="Your offer",
        body="A reward is available.",
        link=None,
        allow_send=authorize,
        reconcile_only=scenario == "uncertain",
    )
    assert (outcome.status, outcome.reason) == (status, reason)
    client.request.assert_awaited_once_with("GET", f"loyaltyObject/{object_id}")
    assert authorize.await_count == int(scenario == "quota")

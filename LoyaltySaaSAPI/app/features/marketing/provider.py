import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from html import escape
from urllib.parse import urlsplit
from uuid import UUID

from app.core.config import settings
from app.features.marketing.model import RecipientStatus
from app.features.wallet.google import GoogleError, GoogleWallet, localized_string

_URLS = re.compile(r"https?://[^\s<>]+", re.IGNORECASE)


@dataclass(frozen=True)
class Outcome:
    status: RecipientStatus
    reason: str | None = None
    retry_after: float | None = None


def _known_message(resource: dict, message_id: str) -> bool:
    messages = resource.get("messages")
    return isinstance(messages, list) and any(
        isinstance(message, dict) and message.get("id") == message_id
        for message in messages
    )


def _pass_links(body: str, link: str | None) -> bool:
    frontend = urlsplit(settings.PUBLIC_BASE_URL)
    urls = [*_URLS.findall(body), *([link] if link else [])]
    try:
        return all(
            (parts := urlsplit(value)).scheme == "https"
            and parts.netloc.lower() == frontend.netloc.lower()
            for value in urls
        )
    except ValueError:
        return False


def _retryable(error: GoogleError) -> Outcome:
    if error.retry_after is not None:
        return Outcome(RecipientStatus.PENDING, error.code, error.retry_after)
    return Outcome(RecipientStatus.FAILED, error.code)


async def send_message(
    client: GoogleWallet,
    *,
    class_id: str,
    object_id: str,
    campaign_id: UUID,
    title: str,
    body: str,
    link: str | None,
    allow_send: Callable[[], Awaitable[bool | str]],
    reconcile_only: bool = False,
    title_ar: str | None = None,
    body_ar: str | None = None,
    language: str | None = None,
) -> Outcome:
    message_id = f"campaign-{campaign_id.hex}"
    path = f"loyaltyObject/{object_id}"
    prefix = re.escape(settings.GOOGLE_WALLET_ISSUER_ID or "")
    if not (
        re.fullmatch(prefix + r"[.]object-[0-9a-f]{32}", object_id)
        and re.fullmatch(prefix + r"[.]class-[0-9a-f]{32}", class_id)
    ):
        return Outcome(RecipientStatus.FAILED, "GOOGLE_ISSUER_MISMATCH")
    try:
        current = await client.request("GET", path)
    except GoogleError as exc:
        if reconcile_only:
            return Outcome(RecipientStatus.FAILED, "GOOGLE_OUTCOME_UNKNOWN")
        if exc.status == 404:
            return Outcome(RecipientStatus.SKIPPED, "GOOGLE_OBJECT_MISSING")
        return _retryable(exc)
    if current.get("id") != object_id or current.get("classId") != class_id:
        return Outcome(RecipientStatus.FAILED, "GOOGLE_RESOURCE_MISMATCH")
    if _known_message(current, message_id):
        return Outcome(RecipientStatus.ACCEPTED)
    if reconcile_only:
        return Outcome(RecipientStatus.FAILED, "GOOGLE_OUTCOME_UNKNOWN")
    if (
        current.get("hasUsers") is not True
        or str(current.get("state")).upper() != "ACTIVE"
    ):
        return Outcome(RecipientStatus.SKIPPED, "GOOGLE_PASS_NOT_SAVED_OR_ACTIVE")
    if not _pass_links(
        "\n".join(
            text for text in (title, body, title_ar, body_ar) if text is not None
        ),
        link,
    ):
        return Outcome(RecipientStatus.SKIPPED, "GOOGLE_LINK_NOT_PASS_RELATED")
    if isinstance(current.get("messages"), list) and len(current["messages"]) >= 10:
        return Outcome(RecipientStatus.SKIPPED, "GOOGLE_MESSAGE_CAPACITY")
    allowed = await allow_send()
    if isinstance(allowed, str):
        return Outcome(RecipientStatus.SKIPPED, allowed)
    if not allowed:
        return Outcome(RecipientStatus.SKIPPED, "GOOGLE_MARKETING_INELIGIBLE")
    arabic = language == "ar" and title_ar is not None and body_ar is not None
    if arabic:
        title, body = title_ar, body_ar
    link_label = "عرض التفاصيل" if arabic else "View offer"
    offer = f'\n\n<a href="{escape(link)}">{link_label}</a>' if link else ""
    body = escape(body, quote=False) + offer
    message = {
        "id": message_id,
        "header": title,
        "body": body,
        "messageType": "TEXT_AND_NOTIFY",
    }
    if language is None and title_ar is not None:
        message["localizedHeader"] = localized_string(title, title_ar)
    if language is None and body_ar is not None:
        message["localizedBody"] = localized_string(
            body, escape(body_ar, quote=False) + offer
        )
    try:
        response = await client.request(
            "POST", f"{path}/addMessage", {"message": message}
        )
    except GoogleError as exc:
        if exc.code == "GOOGLE_NOTIFICATION_QUOTA":
            return Outcome(RecipientStatus.SKIPPED, exc.code)
        if exc.status == 429:
            return _retryable(exc)
        if exc.retry_after is None and exc.status != 409:
            return _retryable(exc)
        # Google documents a message ID but explicitly permits duplicate IDs.
        # Observe the object after uncertain writes and never blindly post again.
        try:
            observed = await client.request("GET", path)
        except GoogleError:
            return Outcome(
                RecipientStatus.PROCESSING, "GOOGLE_RECONCILIATION_PENDING", 30
            )
        if (
            observed.get("id") == object_id
            and observed.get("classId") == class_id
            and _known_message(observed, message_id)
        ):
            return Outcome(RecipientStatus.ACCEPTED)
        return Outcome(RecipientStatus.PROCESSING, "GOOGLE_RECONCILIATION_PENDING", 30)
    resource = response.get("resource")
    if (
        not isinstance(resource, dict)
        or resource.get("id") != object_id
        or resource.get("classId") != class_id
        or not _known_message(resource, message_id)
    ):
        return Outcome(RecipientStatus.PROCESSING, "GOOGLE_RECONCILIATION_PENDING", 30)
    return Outcome(RecipientStatus.ACCEPTED)

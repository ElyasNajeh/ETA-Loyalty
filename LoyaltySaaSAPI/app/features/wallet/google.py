"""Google Wallet REST and Save to Wallet signing."""

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit

import certifi
import httpx
import urllib3
from anyio import to_thread
from google.auth import exceptions, jwt
from google.auth.credentials import TokenState
from google.auth.transport.urllib3 import Request
from google.oauth2.service_account import Credentials

from app.core.config import Settings, settings
from app.core.logging import log_event

TOKEN_URL = "https://oauth2.googleapis.com/token"
WALLET_URL = "https://walletobjects.googleapis.com/walletobjects/v1/"
WALLET_SCOPE = "https://www.googleapis.com/auth/wallet_object.issuer"
AMBIGUOUS_ERRORS = frozenset(
    {"GOOGLE_TRANSPORT", "GOOGLE_UNAVAILABLE", "GOOGLE_INVALID_RESPONSE"}
)


def _notification_quota(response: httpx.Response) -> bool:
    # Generic rate limits and project quota failures must keep their normal backoff.
    try:
        error = response.json()["error"]
        return error.get("status") == "QuotaExceededException" or any(
            entry.get("reason") == "QuotaExceededException"
            for group in ("errors", "details")
            for entry in error.get(group, [])
            if isinstance(entry, dict)
        )
    except (ValueError, KeyError, AttributeError, TypeError):
        return False


def localized_string(english: str, arabic: str) -> dict:
    return {
        "defaultValue": {"language": "en", "value": english},
        "translatedValues": [{"language": "ar", "value": arabic}],
    }


class GoogleError(Exception):
    def __init__(
        self,
        code: str,
        *,
        status: int = 0,
        retry_after: float | None = None,
        stage: str | None = None,
        differing_fields: tuple[str, ...] = (),
    ):
        super().__init__(code)
        self.code = code
        self.status = status
        self.retry_after = retry_after
        self.stage = stage
        self.differing_fields = differing_fields


def load_google_credentials(config: Settings = settings) -> Credentials:
    try:
        raw = Path(config.GOOGLE_WALLET_CREDENTIALS_PATH or "").read_bytes()
        if len(raw) > 65_536:
            raise ValueError
        info = json.loads(raw)
        if (
            info.get("type") != "service_account"
            or info.get("project_id") != config.GOOGLE_WALLET_PROJECT_ID
            or info.get("token_uri") != TOKEN_URL
            or info.get("universe_domain", "googleapis.com") != "googleapis.com"
            or not str(info.get("client_email", "")).endswith(
                ".iam.gserviceaccount.com"
            )
        ):
            raise ValueError
        return Credentials.from_service_account_info(info, scopes=[WALLET_SCOPE])
    except Exception:
        raise RuntimeError(
            "Google Wallet service account configuration is invalid or unreadable."
        ) from None


def retry_after(value: str | None) -> float:
    if not value:
        return 0
    if value.isascii() and value.isdecimal():
        return min(int(value[:6]), 86_400)
    try:
        return min(
            max(
                (
                    parsedate_to_datetime(value) - datetime.now(timezone.utc)
                ).total_seconds(),
                0,
            ),
            86_400,
        )
    except (TypeError, ValueError, OverflowError):
        return 0


class GoogleWallet:
    def __init__(
        self,
        credentials: Credentials,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.credentials = credentials
        self._refresh_lock = asyncio.Lock()
        self._requests = asyncio.Semaphore(8)
        self._timeout = settings.GOOGLE_WALLET_REQUEST_TIMEOUT_SECONDS
        self._oauth = urllib3.PoolManager(
            cert_reqs="CERT_REQUIRED",
            ca_certs=certifi.where(),
            timeout=self._timeout,
            retries=False,
        )
        self._client = httpx.AsyncClient(
            base_url=WALLET_URL,
            timeout=self._timeout,
            trust_env=False,
            transport=transport,
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=8),
        )
        # Provider clients can include request identifiers and decoded response content.
        for logger in ("httpx", "httpcore", "google.auth", "urllib3"):
            logging.getLogger(logger).setLevel(logging.CRITICAL)

    async def aclose(self) -> None:
        await self._client.aclose()
        self._oauth.clear()

    def _refresh(self) -> None:
        def request(url, method="GET", body=None, headers=None, **kwargs):
            if url != TOKEN_URL:
                raise GoogleError("GOOGLE_OAUTH_CONFIGURATION")
            return Request(self._oauth)(
                url,
                method=method,
                body=body,
                headers=headers,
                timeout=self._timeout,
                redirect=False,
            )

        self.credentials.refresh(request)

    async def _access_token(self, rejected: str | None = None) -> str:
        async with self._refresh_lock:
            if (
                self.credentials.token_state is not TokenState.FRESH
                or self.credentials.token == rejected
            ):
                try:
                    await to_thread.run_sync(self._refresh)
                except exceptions.RefreshError as exc:
                    raise GoogleError(
                        "GOOGLE_OAUTH_REJECTED",
                        retry_after=30 if exc.retryable else None,
                    ) from None
                except (exceptions.TransportError, OSError):
                    raise GoogleError(
                        "GOOGLE_OAUTH_UNREACHABLE", retry_after=30
                    ) from None
            token = self.credentials.token
            if not token:
                raise GoogleError("GOOGLE_OAUTH_INVALID_RESPONSE")
            return token

    async def request(
        self, method: str, path: str, payload: dict | None = None
    ) -> dict:
        resource = re.fullmatch(
            r"(?:issuer|loyaltyClass|loyaltyObject)(?:/[a-zA-Z0-9_.-]{1,80})?", path
        )
        message = method == "POST" and re.fullmatch(
            r"loyaltyObject/[0-9]{1,24}[.]object-[0-9a-f]{32}/addMessage", path
        )
        if not resource and not message:
            raise GoogleError("GOOGLE_INVALID_RESOURCE")
        async with self._requests:
            token = await self._access_token()
            try:
                response = await self._client.request(
                    method,
                    path,
                    json=payload,
                    headers={"Authorization": f"Bearer {token}"},
                )
                if response.status_code == 401:
                    token = await self._access_token(rejected=token)
                    response = await self._client.request(
                        method,
                        path,
                        json=payload,
                        headers={"Authorization": f"Bearer {token}"},
                    )
            except httpx.TransportError:
                raise GoogleError("GOOGLE_TRANSPORT", retry_after=30) from None
        status = response.status_code
        if (
            status in {400, 403, 429}
            and (
                message
                or (payload and payload.get("notifyPreference") == "notifyOnUpdate")
            )
            and _notification_quota(response)
        ):
            raise GoogleError("GOOGLE_NOTIFICATION_QUOTA", status=status)
        if status == 429 or status >= 500:
            raise GoogleError(
                "GOOGLE_RATE_LIMIT" if status == 429 else "GOOGLE_UNAVAILABLE",
                status=status,
                retry_after=max(30, retry_after(response.headers.get("Retry-After"))),
            )
        if status not in {200, 201}:
            code = {
                401: "GOOGLE_OAUTH_REJECTED",
                403: "GOOGLE_ACCESS_DENIED",
                404: "GOOGLE_NOT_FOUND",
                409: "GOOGLE_CONFLICT",
            }.get(status, "GOOGLE_REQUEST_REJECTED")
            if status == 400 and path.startswith("loyaltyObject") and not message:
                code = "GOOGLE_OBJECT_REQUEST_REJECTED"
                try:
                    errors = response.json()["error"]["errors"]
                    if any(
                        error.get("reason") in {"classNotFound", "classNotApproved"}
                        for error in errors
                    ):
                        code = "GOOGLE_OBJECT_CLASS_UNAVAILABLE"
                except (ValueError, KeyError, TypeError, AttributeError):
                    pass
            raise GoogleError(code, status=status)
        try:
            resource = response.json()
        except ValueError:
            raise GoogleError("GOOGLE_INVALID_RESPONSE", retry_after=30) from None
        if not isinstance(resource, dict):
            raise GoogleError("GOOGLE_INVALID_RESPONSE", retry_after=30)
        return resource

    def save_url(self, object_id: str) -> str:
        claims = {
            "iss": self.credentials.service_account_email,
            "aud": "google",
            "typ": "savetowallet",
            "iat": int(datetime.now(timezone.utc).timestamp()),
            "origins": [urlsplit(settings.PUBLIC_BASE_URL).netloc],
            "payload": {"loyaltyObjects": [{"id": object_id}]},
        }
        try:
            token = jwt.encode(self.credentials.signer, claims).decode("ascii")
        except (exceptions.GoogleAuthError, OSError, TypeError, ValueError):
            raise GoogleError("GOOGLE_SAVE_SIGNING_FAILED", stage="save_jwt") from None
        return f"https://pay.google.com/gp/v/save/{token}"

    async def synchronize(
        self,
        collection: str,
        desired: dict,
        *,
        allow_create: bool = True,
        before_write: Callable[[], Awaitable[None]] | None = None,
        notify_balance: bool = False,
        reserve_alert: Callable[[], Awaitable[int]] | None = None,
    ) -> dict:
        resource_path = f"{collection}/{desired['id']}"
        try:
            current = await self.request("GET", resource_path)
        except GoogleError as exc:
            if exc.status != 404:
                raise
            if not allow_create:
                raise GoogleError("GOOGLE_SUBSCRIPTION_REQUIRED", status=403) from None
            if before_write is not None:
                await before_write()
            initial = {
                key: value for key, value in desired.items() if value is not None
            }
            if collection == "loyaltyClass":
                initial["reviewStatus"] = "UNDER_REVIEW"
            try:
                current = await self.request("POST", collection, initial)
            except GoogleError as conflict:
                if conflict.status != 409:
                    raise
                current = await self.request("GET", resource_path)

        self._validate_identity(collection, current, desired)
        if collection == "loyaltyObject" and "textModulesData" in desired:
            # PATCH replaces arrays. Preserve modules outside ETA's activity field.
            others = [
                item
                for item in current.get("textModulesData") or []
                if isinstance(item, dict) and item.get("id") != "latest-transaction"
            ]
            desired = {
                **desired,
                "textModulesData": others + desired["textModulesData"],
            }
        changes = _differences(collection, current, desired)
        if collection == "loyaltyClass":
            review = review_status(current)
            if (review == "DRAFT" and allow_create) or (
                changes and review in {"APPROVED", "UNDER_REVIEW"}
            ):
                changes["reviewStatus"] = "UNDER_REVIEW"
            elif changes and review == "DRAFT":
                changes["reviewStatus"] = "DRAFT"
            elif changes:
                raise class_review_failure(review)
        if changes:
            current_points = current.get("loyaltyPoints")
            updated_points = changes.get("loyaltyPoints")
            if (
                isinstance(current_points, dict)
                and isinstance(updated_points, dict)
                and current_points.get("localizedLabel") is not None
                and "localizedLabel" not in updated_points
            ):
                # PATCH preserves omitted nested fields, including a previous stamp label.
                changes["loyaltyPoints"] = {**updated_points, "localizedLabel": None}
            if (
                notify_balance
                and collection == "loyaltyObject"
                and desired.get("state") == "ACTIVE"
                and str(current.get("state")).upper() == "ACTIVE"
                and current.get("hasUsers") is True
                and isinstance(current_points, dict)
                and isinstance(updated_points, dict)
                and not _loyalty_balance_matches(
                    current_points.get("balance"), updated_points.get("balance")
                )
            ):
                if reserve_alert and await reserve_alert():
                    log_event(
                        logging.INFO,
                        "google_balance_alert_skipped",
                        reason="GOOGLE_NOTIFICATION_QUOTA",
                    )
                else:
                    changes["notifyPreference"] = "notifyOnUpdate"
            if before_write is not None:
                await before_write()
            try:
                current = await self.request("PATCH", resource_path, changes)
            except GoogleError as exc:
                if (
                    exc.code != "GOOGLE_NOTIFICATION_QUOTA"
                    or "notifyPreference" not in changes
                ):
                    raise
                log_event(
                    logging.WARNING,
                    "google_balance_alert_skipped",
                    reason=exc.code,
                    provider_status=exc.status,
                )
                del changes["notifyPreference"]
                if before_write is not None:
                    await before_write()
                current = await self.request("PATCH", resource_path, changes)
            self._validate_identity(collection, current, desired)
            remaining = _differences(collection, current, desired)
            if remaining:
                current = await self.request("GET", resource_path)
                self._validate_identity(collection, current, desired)
                remaining = _differences(collection, current, desired)
                if remaining:
                    raise GoogleError(
                        "GOOGLE_RECONCILIATION_REQUIRED",
                        retry_after=30,
                        differing_fields=tuple(remaining),
                    )
            if "notifyPreference" in changes:
                log_event(
                    logging.INFO,
                    "google_balance_update_accepted",
                    notification_requested=True,
                )
            if "merchantLocations" in changes:
                log_event(
                    logging.INFO,
                    "google_locations_reconciled",
                    location_count=len(changes["merchantLocations"]),
                )
        return current

    @staticmethod
    def _validate_identity(collection: str, current: dict, desired: dict) -> None:
        if current.get("id") != desired["id"]:
            raise GoogleError("GOOGLE_RESOURCE_MISMATCH")
        if collection == "loyaltyObject" and (
            current.get("classId") != desired["classId"]
            or not isinstance(current.get("barcode"), dict)
            or current["barcode"].get("value") != desired["barcode"]["value"]
            or not _matches(
                _barcode_type(current["barcode"].get("type")),
                desired["barcode"]["type"],
            )
        ):
            raise GoogleError("GOOGLE_RESOURCE_MISMATCH")


def class_review_failure(review: str | None) -> GoogleError:
    if review == "REJECTED":
        return GoogleError("GOOGLE_CLASS_REJECTED", stage="class_review")
    if review in {"DRAFT", "UNDER_REVIEW"}:
        return GoogleError("GOOGLE_CLASS_REVIEW_REQUIRED", stage="class_review")
    return GoogleError(
        "GOOGLE_CLASS_STATUS_UNKNOWN", stage="class_review", retry_after=30
    )


def review_status(resource: dict) -> str:
    value = str(resource.get("reviewStatus", "")).replace("_", "").lower()
    return {
        "draft": "DRAFT",
        "underreview": "UNDER_REVIEW",
        "approved": "APPROVED",
        "rejected": "REJECTED",
    }.get(value, "UNKNOWN")


def _differences(collection: str, current: dict, desired: dict) -> dict:
    return {
        key: value
        for key, value in desired.items()
        if key != "id"
        and not (
            _class_field_matches(current, key, value)
            if collection == "loyaltyClass"
            else _object_field_matches(current.get(key), key, value)
        )
    }


_LOCALIZED_CLASS_NAMES = {
    "issuerName": "localizedIssuerName",
    "programName": "localizedProgramName",
}
_HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


def _localized_default_value(localized: object) -> object:
    if isinstance(localized, dict):
        default = localized.get("defaultValue")
        if isinstance(default, dict):
            return default.get("value")
    return None


def _class_field_matches(current: dict, key: str, desired: object) -> bool:
    value = current.get(key)
    if key not in current and key in _LOCALIZED_CLASS_NAMES:
        # Google can return only the localized representation for bilingual names.
        value = _localized_default_value(current.get(_LOCALIZED_CLASS_NAMES[key]))
    if (
        key == "hexBackgroundColor"
        and isinstance(value, str)
        and isinstance(desired, str)
        and _HEX_COLOR.fullmatch(value)
        and _HEX_COLOR.fullmatch(desired)
    ):
        return value.lower() == desired.lower()
    return _matches(value, desired)


def _barcode_type(value: object) -> object:
    # Google returns the documented legacy enum spelling for existing objects.
    return "QR_CODE" if value in ("qrCode", "qrcode") else value


def _object_field_matches(current: object, key: str, desired: object) -> bool:
    if key == "barcode" and isinstance(current, dict):
        current = {**current, "type": _barcode_type(current.get("type"))}
    if (
        key == "loyaltyPoints"
        and isinstance(current, dict)
        and isinstance(desired, dict)
    ):
        # Google can omit the duplicate plain label when it returns the localized label.
        has_localized_label = "localizedLabel" in desired
        if "label" not in current and has_localized_label:
            current = {
                **current,
                "label": _localized_default_value(current.get("localizedLabel")),
            }
        if not has_localized_label and current.get("localizedLabel") is not None:
            return False
        if not _loyalty_balance_matches(current.get("balance"), desired.get("balance")):
            return False
    return _matches(current, desired)


def _loyalty_balance_matches(current: object, desired: object) -> bool:
    if not isinstance(current, dict) or not isinstance(desired, dict):
        return False
    variants = [
        key
        for key in ("string", "int", "double", "money")
        if current.get(key) is not None
    ]
    if len(variants) != 1:
        return False
    key = variants[0]
    value, expected = current[key], desired.get(key)
    return type(value) is type(expected) and value == expected


def _matches(current, desired) -> bool:
    # Google may add output-only keys and omit empty optional fields.
    if isinstance(desired, dict):
        return isinstance(current, dict) and all(
            _matches(current.get(key), value) for key, value in desired.items()
        )
    if isinstance(desired, list):
        return (current is None and not desired) or (
            isinstance(current, list)
            and len(current) == len(desired)
            and all(
                _matches(left, right)
                for left, right in zip(current, desired, strict=True)
            )
        )
    return current == desired or (
        isinstance(current, str)
        and current.upper() in {"ACTIVE", "INACTIVE", "QR_CODE"}
        and current.upper() == desired
    )

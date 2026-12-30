import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from pydantic import SecretStr

from app import main
from app.core.config import settings
from app.features.wallet.google import GoogleWallet, TOKEN_URL
from app.features.wallet.passkit import Credentials, load_credentials

TEAM = "WALLETTEST"
PASS_TYPE = "pass.example.tests.loyalty"


@pytest.fixture
def purchase_after_trial():
    async def purchase(client, merchant, branch):
        root = f"/api/v1/merchants/{merchant.id}/subscription"
        trial = await client.post(
            f"{root}/trial", json={"branch_ids": [str(branch.id)]}
        )
        assert (
            trial.status_code == 409
            and trial.json()["code"] == "SUBSCRIPTION_ALREADY_PURCHASED"
        )
        data = {
            "subscription_type": "ANNUAL",
            "payment_type": "NEW_SUBSCRIPTION",
            "branch_ids": [str(branch.id)],
        }
        preview = await client.post(f"{root}/purchase/preview", json=data)
        assert preview.status_code == 200, preview.text
        quote = preview.json()
        confirmed = await client.post(
            f"{root}/purchase",
            json={
                **data,
                "payment": {
                    "quote": quote["quote"],
                    "quoted_at": quote["quoted_at"],
                    "idempotency_key": str(uuid4()),
                    "method": "CASH",
                    "amount": quote["final_price"],
                    "paid_at": (
                        datetime.now(timezone.utc) - timedelta(seconds=10)
                    ).isoformat(),
                },
            },
        )
        assert confirmed.status_code == 201, confirmed.text

    return purchase


@dataclass
class TestSigner:
    credentials: Credentials
    root_pem: bytes


def _certificate(subject, key, *, issuer=None, issuer_key=None, ca=None):
    now = datetime.now(timezone.utc)
    return (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer or subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=10))
        .add_extension(
            x509.BasicConstraints(ca=ca is not None, path_length=ca), critical=True
        )
        .sign(issuer_key or key, hashes.SHA256())
    )


@pytest.fixture(scope="session")
def wallet_pem():
    root_key, intermediate_key, pass_key = (
        rsa.generate_private_key(65537, 2048) for _ in range(3)
    )
    root_name = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, "Task 07 test root")]
    )
    intermediate_name = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, "Task 07 test intermediate")]
    )
    pass_name = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, "Task 07 test signer"),
            x509.NameAttribute(NameOID.USER_ID, PASS_TYPE),
            x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, TEAM),
        ]
    )
    root = _certificate(root_name, root_key, ca=1)
    intermediate = _certificate(
        intermediate_name,
        intermediate_key,
        issuer=root_name,
        issuer_key=root_key,
        ca=0,
    )
    signer = _certificate(
        pass_name, pass_key, issuer=intermediate_name, issuer_key=intermediate_key
    )
    return {
        "APPLE_ROOT_CERT_PATH": root.public_bytes(serialization.Encoding.PEM),
        "APPLE_WWDR_CERT_PATH": intermediate.public_bytes(serialization.Encoding.PEM),
        "APPLE_CERT_PATH": signer.public_bytes(serialization.Encoding.PEM),
        "APPLE_KEY_PATH": pass_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ),
    }


@pytest.fixture
def wallet_signer(wallet_pem, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "APPLE_WALLET_ENABLED", True)
    monkeypatch.setattr(settings, "APPLE_TEAM_ID", TEAM)
    monkeypatch.setattr(settings, "APPLE_PASS_TYPE_ID", PASS_TYPE)
    monkeypatch.setattr(
        settings, "APPLE_WEB_SERVICE_URL", "https://passes.example.test/apple-wallet"
    )
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://frontend.example.test")
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(
        settings,
        "APPLE_TOKEN_ENCRYPTION_KEY",
        SecretStr(Fernet.generate_key().decode("ascii")),
    )
    for setting, payload in wallet_pem.items():
        path = tmp_path / f"{setting}.pem"
        path.write_bytes(payload)
        monkeypatch.setattr(settings, setting, str(path))
    return TestSigner(load_credentials(), wallet_pem["APPLE_ROOT_CERT_PATH"])


@pytest_asyncio.fixture
async def wallet_browser(wallet_signer, browser):
    return browser


ISSUER = "1000000000000080"
PROJECT = "wallet-fixture"


class Provider:
    def __init__(self):
        self.classes = {}
        self.objects = {}
        self.calls = []
        self.failure = None
        self.normalize_class = False
        self.legacy_barcode = False
        self.normalize_object_label = False
        self.balance_alerts = []

    def response_resource(self, kind, resource):
        if kind == "loyaltyObject":
            normalized = resource.copy()
            if self.legacy_barcode and resource["barcode"]["type"] == "QR_CODE":
                normalized["barcode"] = {
                    **resource["barcode"],
                    "type": "qrCode",
                    "renderEncoding": "UTF_8",
                }
            if (
                self.normalize_object_label
                and "localizedLabel" in resource["loyaltyPoints"]
            ):
                points = resource["loyaltyPoints"].copy()
                points.pop("label", None)
                normalized["loyaltyPoints"] = points
            return normalized
        if not self.normalize_class or kind != "loyaltyClass":
            return resource
        normalized = resource.copy()
        for plain, localized in (
            ("issuerName", "localizedIssuerName"),
            ("programName", "localizedProgramName"),
        ):
            if localized in normalized:
                del normalized[plain]
        normalized["hexBackgroundColor"] = normalized["hexBackgroundColor"].lower()
        return normalized

    async def request(self, request):
        assert request.url.host == "walletobjects.googleapis.com"
        assert request.headers["Authorization"] == "Bearer synthetic-token"
        _, collection_path = request.url.path.split("/v1/", 1)
        kind, _, resource_id = collection_path.partition("/")
        rows = self.classes if kind == "loyaltyClass" else self.objects
        self.calls.append((request.method, kind))
        if self.failure:
            return self.failure
        if request.method == "GET":
            return (
                httpx.Response(
                    200, json=self.response_resource(kind, rows[resource_id])
                )
                if resource_id in rows
                else httpx.Response(404)
            )
        payload = json.loads(request.content)
        if request.method == "POST":
            if payload["id"] in rows:
                return httpx.Response(409)
            if kind == "loyaltyClass":
                assert payload["reviewStatus"] == "UNDER_REVIEW"
            rows[payload["id"]] = payload
            return httpx.Response(201, json=self.response_resource(kind, payload))
        assert request.method == "PATCH"
        if payload.pop("notifyPreference", None) == "notifyOnUpdate":
            self.balance_alerts.append(
                (resource_id, payload["loyaltyPoints"]["balance"])
            )
        if kind == "loyaltyClass" and payload.get("reviewStatus") == "UNDER_REVIEW":
            payload["reviewStatus"] = "APPROVED"
        if kind == "loyaltyObject" and "loyaltyPoints" in payload:
            points = rows[resource_id]["loyaltyPoints"]
            for field, value in payload.pop("loyaltyPoints").items():
                if value is None:
                    points.pop(field, None)
                else:
                    points[field] = value
        rows[resource_id].update(payload)
        return httpx.Response(200, json=self.response_resource(kind, rows[resource_id]))


@pytest.fixture
def google_configuration(wallet_pem, tmp_path, monkeypatch):
    key = wallet_pem["APPLE_KEY_PATH"].decode()
    path = tmp_path / "synthetic-account.json"
    path.write_text(
        json.dumps(
            {
                "type": "service_account",
                "project_id": PROJECT,
                "client_email": "fixture@wallet-fixture.iam.gserviceaccount.com",
                "private_key_id": "synthetic-id",
                "private_key": key,
                "token_uri": TOKEN_URL,
            }
        ),
        encoding="utf-8",
    )
    for field, value in {
        "GOOGLE_WALLET_ENABLED": True,
        "GOOGLE_WALLET_ISSUER_ID": ISSUER,
        "GOOGLE_WALLET_PROJECT_ID": PROJECT,
        "GOOGLE_WALLET_CREDENTIALS_PATH": str(path),
        "GOOGLE_WALLET_ASSET_BASE_URL": "https://api.wallet.test",
        "PUBLIC_BASE_URL": "https://front.wallet.test",
        "UPLOAD_DIR": str(tmp_path / "uploads"),
    }.items():
        monkeypatch.setattr(settings, field, value)
    return (
        serialization.load_pem_private_key(key.encode(), None)
        .public_key()
        .public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )


@pytest_asyncio.fixture
async def google_provider(google_configuration, monkeypatch):
    provider = Provider()

    def test_client(credentials):
        credentials.token = "synthetic-token"
        credentials.expiry = datetime.now(timezone.utc).replace(
            tzinfo=None
        ) + timedelta(hours=1)
        return GoogleWallet(
            credentials, transport=httpx.MockTransport(provider.request)
        )

    monkeypatch.setattr(main, "GoogleWallet", test_client)
    return provider


@pytest_asyncio.fixture
async def google_browser(google_provider, browser):
    return browser

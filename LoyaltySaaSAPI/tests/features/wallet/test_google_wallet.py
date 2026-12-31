import asyncio
import json
from datetime import datetime, timedelta, timezone
from io import BytesIO
from urllib.parse import urlsplit
from uuid import uuid4
from zipfile import ZipFile

import httpx
import jwt
import pytest
from PIL import Image
from sqlalchemy import Interval, bindparam, event, func, select, text, update

from app import main
from app.core.config import Settings, settings
from app.features.authorization.registry import RoleName
from app.features.customers.model import Customer
from app.features.customers.proof import PROOF_COOKIE, _cipher
from app.features.marketing.model import Campaign
from app.features.merchants.model import Merchant
from app.features.subscriptions.model import Subscription
from app.features.subscriptions.transition import process_expirations
from app.features.wallet import google_service, worker
from app.features.wallet.google import (
    GoogleError,
    GoogleWallet,
    _differences,
    load_google_credentials,
    localized_string,
)
from app.features.wallet.model import GoogleClass, GoogleObject, JobStatus, WalletJob

ISSUER = "1000000000000080"
PROJECT = "wallet-fixture"
API = "/api/v1"


async def enroll(client, branch, phone="+12025550143", *, language="ar"):
    return await client.post(
        f"{API}/public/customers/enroll/{branch.registration_code}",
        json={
            "full_name": "Fixture Cardholder",
            "consent_language": language,
            "date_of_birth": "1990-02-28",
            "phone": phone,
        },
    )


def issue_path(merchant):
    return f"{API}/public/customers/google-wallet/{merchant.slug}"


def decode(response, cert):
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    url = urlsplit(response.json()["save_url"])
    assert url.hostname == "pay.google.com" and url.path.startswith("/gp/v/save/")
    claims = jwt.decode(
        url.path.rsplit("/", 1)[-1], cert, algorithms=["RS256"], audience="google"
    )
    assert claims["typ"] == "savetowallet" and claims["origins"] == [
        "front.wallet.test"
    ]
    assert claims["iss"] == "fixture@wallet-fixture.iam.gserviceaccount.com"
    assert set(claims["payload"]) == {"loyaltyObjects"}
    [identity] = claims["payload"]["loyaltyObjects"]
    assert list(identity) == ["id"]
    return identity["id"]


async def reviewed(client, provider, merchant):
    pending = await client.post(issue_path(merchant))
    assert pending.status_code == 409, pending.text
    assert pending.json()["detail"]["code"] == "GOOGLE_CLASS_REVIEW_REQUIRED"
    assert not provider.objects
    [remote] = list(provider.classes.values())
    assert remote["reviewStatus"] == "UNDER_REVIEW"
    remote["reviewStatus"] = "APPROVED"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_existing_google_draft_is_submitted_without_replacing_its_identity(
    google_browser,
    google_provider,
    google_configuration,
    make_tenant,
):
    merchant, branches = await make_tenant()
    async with google_browser() as member:
        assert (await enroll(member, branches[0])).status_code == 202
        assert (await member.post(issue_path(merchant))).status_code == 409
        [class_id] = google_provider.classes
        google_provider.classes[class_id]["reviewStatus"] = "DRAFT"
        object_id = decode(
            await member.post(issue_path(merchant)), google_configuration
        )
        assert list(google_provider.classes) == [class_id]
        assert google_provider.objects[object_id]["classId"] == class_id
        assert google_provider.calls.count(("POST", "loyaltyClass")) == 1
        assert google_provider.calls.count(("PATCH", "loyaltyClass")) == 1


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changed_field,changed_value",
    [("type", "CODE_128"), ("value", "different-customer")],
)
async def test_google_reuses_existing_qr_code_and_blocks_wrong_barcode(
    google_browser,
    google_provider,
    google_configuration,
    make_tenant,
    changed_field,
    changed_value,
):
    merchant, branches = await make_tenant()
    google_provider.legacy_barcode = True
    async with google_browser() as member:
        assert (await enroll(member, branches[0])).status_code == 202
        await reviewed(member, google_provider, merchant)
        issued = decode(await member.post(issue_path(merchant)), google_configuration)
        assert (
            decode(await member.post(issue_path(merchant)), google_configuration)
            == issued
        )
        assert google_provider.calls.count(("POST", "loyaltyObject")) == 1
        assert ("PATCH", "loyaltyObject") not in google_provider.calls
        google_provider.objects[issued]["loyaltyPoints"]["balance"] = {"string": "9"}
        assert (
            decode(await member.post(issue_path(merchant)), google_configuration)
            == issued
        )
        assert google_provider.objects[issued]["loyaltyPoints"]["balance"] == {
            "string": "0"
        }
        assert google_provider.calls.count(("PATCH", "loyaltyObject")) == 1
        google_provider.objects[issued]["barcode"][changed_field] = changed_value
        refused = await member.post(issue_path(merchant))
        assert refused.status_code == 503
        assert refused.json()["detail"]["code"] == "GOOGLE_WALLET_UNAVAILABLE"
        assert list(google_provider.objects) == [issued]
        assert google_provider.calls.count(("PATCH", "loyaltyObject")) == 1


@pytest.mark.integration
@pytest.mark.asyncio
async def test_google_issues_and_updates_against_provider_normalized_classes(
    google_browser, google_provider, google_configuration, make_tenant, make_user, login
):
    tenant = await make_tenant()
    merchant, branches = tenant
    owner = await make_user("google-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    google_provider.normalize_class = True
    async with google_browser() as member, google_browser() as staff:
        await login(staff, owner.username)
        assert (
            await staff.patch(
                f"{API}/my/merchant", json={"name_ar": "متجر", "name_en": merchant.name}
            )
        ).status_code == 200
        design_path = f"{API}/my/merchant/card-design"
        assert (
            await staff.patch(
                design_path,
                json={
                    "card_title_en": "Rewards",
                    "card_title_ar": "المكافآت",
                    "background_color": "#ABCDEF",
                },
            )
        ).status_code == 200
        assert (await enroll(member, branches[0])).status_code == 202
        await reviewed(member, google_provider, merchant)
        [class_id] = google_provider.classes
        object_id = decode(
            await member.post(issue_path(merchant)), google_configuration
        )
        assert ("PATCH", "loyaltyClass") not in google_provider.calls

        assert (
            await staff.patch(design_path, json={"background_color": "#ABC123"})
        ).status_code == 200
        assert (
            decode(await member.post(issue_path(merchant)), google_configuration)
            == object_id
        )
        assert google_provider.calls.count(("PATCH", "loyaltyClass")) == 1
        assert list(google_provider.classes) == [class_id]
        assert google_provider.classes[class_id]["hexBackgroundColor"] == "#ABC123"
        assert google_provider.objects[object_id]["classId"] == class_id


def test_google_normalization_does_not_mask_incorrect_class_values():
    desired = {
        "issuerName": "Merchant",
        "programName": "Rewards",
        "localizedProgramName": {
            "defaultValue": {"language": "en", "value": "Rewards"}
        },
        "hexBackgroundColor": "#ABCDEF",
    }
    assert _differences(
        "loyaltyClass",
        {
            "localizedIssuerName": {"defaultValue": {"value": "Different"}},
            "programName": "Different",
            "localizedProgramName": desired["localizedProgramName"],
            "hexBackgroundColor": "#abcdee",
        },
        desired,
    ) == {
        "issuerName": "Merchant",
        "programName": "Rewards",
        "hexBackgroundColor": "#ABCDEF",
    }


@pytest.mark.integration
@pytest.mark.asyncio
async def test_subscription_transition_google_locations_preserve_remote_identity(
    google_browser,
    google_provider,
    google_configuration,
    redis,
    factory,
    make_tenant,
    make_user,
    login,
    purchase_after_trial,
):
    tenant = await make_tenant("Google subscription transitions")
    merchant, branches = tenant
    owner = await make_user(
        "google-billing-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    admin = await make_user("google-billing-admin", role=RoleName.SUPER_ADMIN)
    async with (
        google_browser() as member,
        google_browser() as staff,
        google_browser() as platform,
    ):
        await login(staff, owner.username)
        await login(platform, admin.username)
        updated = await staff.patch(
            f"{API}/my/branches/{branches[0].id}",
            json={
                "latitude": 31.77,
                "longitude": 35.2,
                "proximity_enabled": True,
                "approach_locations": [{"latitude": 31.771, "longitude": 35.2}],
            },
        )
        assert updated.status_code == 200, updated.text
        assert (await enroll(member, branches[0])).status_code == 202
        await reviewed(member, google_provider, merchant)
        object_id = decode(
            await member.post(issue_path(merchant)), google_configuration
        )
        [class_id] = google_provider.classes
        assert google_provider.classes[class_id]["merchantLocations"] == [
            {"latitude": 31.77, "longitude": 35.2},
            {"latitude": 31.771, "longitude": 35.2},
        ]
        async with factory.begin() as db:
            target = await db.scalar(
                select(GoogleClass.id).where(GoogleClass.merchant_id == merchant.id)
            )
            await db.execute(
                update(Subscription)
                .where(Subscription.merchant_id == merchant.id)
                .values(expires_at=func.clock_timestamp())
            )
            assert await process_expirations(db) == 1
        before = len(google_provider.calls)
        denied = await member.post(issue_path(merchant))
        assert (
            denied.status_code == 403
            and denied.json()["detail"]["code"] == "SUBSCRIPTION_EXPIRED"
        )
        assert len(google_provider.calls) == before
        async with factory() as db:
            await google_service.sync_resource(
                db, main.app.state.google_wallet, redis, GoogleClass, target
            )
        assert google_provider.classes[class_id]["merchantLocations"] == []
        assert list(google_provider.objects) == [object_id]
        await purchase_after_trial(platform, merchant, branches[0])
        restored = decode(await member.post(issue_path(merchant)), google_configuration)
        assert restored == object_id and google_provider.classes[class_id][
            "merchantLocations"
        ] == [
            {"latitude": 31.77, "longitude": 35.2},
            {"latitude": 31.771, "longitude": 35.2},
        ]
        assert google_provider.calls.count(("POST", "loyaltyObject")) == 1


@pytest.mark.integration
@pytest.mark.asyncio
async def test_authorized_issuance_reuse_assets_and_dual_wallet(
    wallet_signer,
    google_browser,
    google_provider,
    google_configuration,
    factory,
    make_tenant,
    make_user,
    login,
):
    # The Apple and Google fixtures configure independent providers before app startup.
    tenant = await make_tenant("Shared Merchant")
    merchant, branches = tenant
    foreign, _ = await make_tenant()
    owner = await make_user("google-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    async with (
        google_browser() as member,
        google_browser() as duplicate,
        google_browser() as staff,
    ):
        assert (await login(staff, owner.username)).status_code == 200
        capabilities = (await member.get(f"{API}/public/wallet/capabilities")).json()
        assert capabilities == {
            "apple_available": True,
            "google_available": True,
            "google_supports_text_and_label_colors": False,
        }
        assert (await member.post(issue_path(merchant))).status_code == 401
        assert (await enroll(member, branches[0])).status_code == 202
        assert (await enroll(duplicate, branches[1])).status_code == 202
        assert (await duplicate.post(issue_path(merchant))).status_code == 401
        assert (await member.post(issue_path(foreign))).status_code == 401
        assert (
            await member.post(
                issue_path(merchant), json={"id": "arbitrary", "points": 999}
            )
        ).status_code == 422
        assert not google_provider.calls
        await reviewed(member, google_provider, merchant)
        first, second = await asyncio.gather(
            member.post(issue_path(merchant)), member.post(issue_path(merchant))
        )
        object_id = decode(first, google_configuration)
        assert decode(second, google_configuration) == object_id
        assert google_provider.calls.count(("POST", "loyaltyObject")) == 1
        assert google_provider.calls.count(("POST", "loyaltyClass")) == 1
        assert (
            decode(await member.post(issue_path(merchant)), google_configuration)
            == object_id
        )

        async with factory() as db:
            customer = (await db.scalars(select(Customer))).one()
            original = (await db.scalars(select(GoogleObject))).one()
        remote = google_provider.objects[object_id]
        assert remote["accountName"] == customer.full_name and remote["loyaltyPoints"][
            "balance"
        ] == {"string": "0"}
        assert remote["barcode"] == {"type": "QR_CODE", "value": customer.loyalty_code}
        assert customer.phone not in json.dumps(remote) and str(
            customer.id
        ) not in json.dumps(remote)
        representation = await member.post(
            f"{API}/public/customers/apple-wallet/{merchant.slug}"
        )
        assert (
            representation.status_code == 200
            and representation.headers["content-type"] == "application/vnd.apple.pkpass"
        )
        program = next(iter(google_provider.classes.values()))
        assert program["programName"] == "Shared Merchant Card"
        assert (
            program["homepageUri"]["uri"]
            == f"https://front.wallet.test/rewards/{merchant.slug}"
        )
        asset_path = urlsplit(program["programLogo"]["sourceUri"]["uri"]).path
        logo = await member.get(asset_path)
        assert logo.status_code == 200 and Image.open(BytesIO(logo.content)).size == (
            660,
            660,
        )
        assert (
            await member.get(asset_path.replace(merchant.slug, foreign.slug))
        ).status_code == 404
        assert (
            await member.get(asset_path.replace("default-v1", "a" * 32 + ".png"))
        ).status_code == 404

        status = (await staff.get(f"{API}/my/customers/{customer.id}/wallet")).json()
        assert status["pass_created_at"] and status["google"]["object_provisioned"]
        assert (
            status["google"]["last_save_link_at"]
            and status["google"]["last_reported_has_users"] is None
        )
        assert object_id not in json.dumps(status)

        assert (
            await staff.patch(
                f"{API}/my/customers/{customer.id}", json={"phone": "+12025550144"}
            )
        ).status_code == 200
        assert (await member.post(issue_path(merchant))).status_code == 401
        link = await staff.post(
            f"{API}/my/customers/{customer.id}/recovery-links",
            json={"identity_verified": True},
        )
        token = link.json()["recovery_url"].split("#token=", 1)[1]
        recovered = await member.post(
            f"{API}/public/customers/recovery/consume", json={"token": token}
        )
        assert recovered.status_code == 204
        assert (
            decode(await member.post(issue_path(merchant)), google_configuration)
            == original.object_id
        )


@pytest.mark.integration
@pytest.mark.asyncio
async def test_shared_triggers_and_worker_retry_without_rolling_back_business_data(
    google_browser,
    google_provider,
    google_configuration,
    factory,
    make_tenant,
    make_user,
    login,
    redis,
    monkeypatch,
):
    tenant = await make_tenant()
    merchant, branches = tenant
    owner = await make_user("worker-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    admin = await make_user("worker-admin", role=RoleName.SUPER_ADMIN)
    monkeypatch.setattr(worker, "SessionLocal", factory)

    async def run_jobs(expect=1):
        async with factory.begin() as db:
            claims = await worker._claim_jobs(db, google=True)
        assert len(claims) == expect
        for claim in claims:
            await worker._process_google(
                claim, main.app.state.google_wallet, redis, asyncio.Event()
            )

    async with (
        google_browser() as member,
        google_browser() as staff,
        google_browser() as support,
    ):
        assert (await login(staff, owner.username)).status_code == 200
        assert (await login(support, admin.username)).status_code == 200
        await enroll(member, branches[0])
        await reviewed(member, google_provider, merchant)
        object_id = decode(
            await member.post(issue_path(merchant)), google_configuration
        )
        await run_jobs(2)
        async with factory() as db:
            customer = (await db.scalars(select(Customer))).one()
        google_provider.failure = httpx.Response(429, headers={"Retry-After": "60"})
        assert (
            await staff.patch(
                f"{API}/my/customers/{customer.id}", json={"full_name": "Own Member"}
            )
        ).status_code == 200
        await run_jobs()
        async with factory() as db:
            assert (await db.get(Customer, customer.id)).full_name == "Own Member"
            pending = (
                await db.scalars(
                    select(WalletJob).where(WalletJob.status == JobStatus.PENDING)
                )
            ).one()
            assert pending.last_error == "GOOGLE_RATE_LIMIT"
            assert pending.next_attempt_at - pending.updated_at >= timedelta(seconds=59)
        google_provider.failure = None
        async with factory.begin() as db:
            await db.execute(
                update(WalletJob)
                .where(WalletJob.id == pending.id)
                .values(next_attempt_at=datetime.now(timezone.utc))
            )
        await run_jobs()
        assert google_provider.objects[object_id]["accountName"] == "Own Member"
        assert (
            await staff.patch(
                f"{API}/my/merchant/card-design",
                json={
                    "card_title_ar": "بطاقة المكافآت",
                    "card_title_en": "Updated Design",
                },
            )
        ).status_code == 200
        await run_jobs()
        program = next(iter(google_provider.classes.values()))
        assert program["programName"] == "Updated Design"
        assert program["localizedProgramName"] == {
            "defaultValue": {"language": "en", "value": "Updated Design"},
            "translatedValues": [{"language": "ar", "value": "بطاقة المكافآت"}],
        }
        assert (
            await staff.patch(
                f"{API}/my/merchant",
                json={
                    "name_ar": "متجر",
                    "name_en": merchant.name,
                    "description_ar": "معلومات المتجر",
                    "description_en": "Shop info",
                },
            )
        ).status_code == 200
        await run_jobs()
        program = next(iter(google_provider.classes.values()))
        assert program["localizedIssuerName"]["translatedValues"] == [
            {"language": "ar", "value": "متجر"}
        ]
        about = next(
            module for module in program["textModulesData"] if module["id"] == "about"
        )
        assert about["localizedBody"]["translatedValues"] == [
            {"language": "ar", "value": "معلومات المتجر"}
        ]
        assert (
            await staff.patch(f"{API}/my/merchant", json={"name_ar": "متجر آخر"})
        ).status_code == 200
        await run_jobs()
        program = next(iter(google_provider.classes.values()))
        assert program["localizedIssuerName"]["translatedValues"] == [
            {"language": "ar", "value": "متجر آخر"}
        ]
        assert google_provider.objects[object_id]["id"] == object_id
        assert (
            await support.put(
                f"{API}/merchants/{merchant.id}/status", json={"is_active": False}
            )
        ).status_code == 200
        await run_jobs()
        assert google_provider.objects[object_id]["state"] == "INACTIVE"
        assert (
            await support.put(
                f"{API}/merchants/{merchant.id}/status", json={"is_active": True}
            )
        ).status_code == 200
        await run_jobs()
        assert google_provider.objects[object_id]["state"] == "ACTIVE"
        assert (await member.post(issue_path(merchant))).status_code == 401


@pytest.mark.integration
@pytest.mark.asyncio
async def test_google_proof_expiry_rate_limit_and_query_count(
    google_browser,
    google_provider,
    google_configuration,
    factory,
    make_tenant,
):
    merchant, branches = await make_tenant()
    async with google_browser() as member, google_browser() as outsider:
        await enroll(member, branches[0])
        await reviewed(member, google_provider, merchant)
        expected = decode(await member.post(issue_path(merchant)), google_configuration)
        statements = []
        engine = factory.kw["bind"].sync_engine

        def capture(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        event.listen(engine, "before_cursor_execute", capture)
        try:
            assert (
                decode(await member.post(issue_path(merchant)), google_configuration)
                == expected
            )
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        print(f"Google repeat issuance SQL statements: {len(statements)}")
        proof = member.cookies[PROOF_COOKIE]
        cipher = _cipher()
        expired = cipher.encrypt_at_time(
            cipher.decrypt(proof.encode()),
            int(datetime.now(timezone.utc).timestamp())
            - settings.CUSTOMER_RECOVERY_TTL_SECONDS
            - 1,
        ).decode()
        for value in (expired, "tampered"):
            outsider.cookies.set(PROOF_COOKIE, value, path=f"{API}/public/customers")
            assert (await outsider.post(issue_path(merchant))).status_code == 401
        before = len(google_provider.calls)
        for _ in range(7):
            assert (await outsider.post(issue_path(merchant))).status_code == 401
        assert (await outsider.post(issue_path(merchant))).status_code == 429
        assert len(google_provider.calls) == before


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("GOOGLE_WALLET_PROJECT_ID", "bad project"),
        ("GOOGLE_WALLET_ISSUER_ID", "invalid"),
        ("GOOGLE_WALLET_ASSET_BASE_URL", ""),
        ("GOOGLE_WALLET_ASSET_BASE_URL", "http://example.test"),
        ("GOOGLE_WALLET_ASSET_BASE_URL", "https://localhost"),
        ("PUBLIC_BASE_URL", "http://example.test"),
    ],
)
def test_invalid_google_configuration(config_data, google_configuration, field, value):
    data = {
        key: getattr(settings, key)
        for key in (
            "GOOGLE_WALLET_ENABLED",
            "GOOGLE_WALLET_PROJECT_ID",
            "GOOGLE_WALLET_ISSUER_ID",
            "GOOGLE_WALLET_ASSET_BASE_URL",
            "GOOGLE_WALLET_CREDENTIALS_PATH",
            "PUBLIC_BASE_URL",
        )
    }
    data[field] = value
    with pytest.raises(ValueError):
        Settings(_env_file=None, **{**config_data, **data})


def test_local_google_credential_validation(google_configuration, tmp_path):
    assert load_google_credentials().project_id == PROJECT
    for values in (
        {"GOOGLE_WALLET_PROJECT_ID": "other-project"},
        {"GOOGLE_WALLET_CREDENTIALS_PATH": str(tmp_path / "missing.json")},
    ):
        with pytest.raises(
            RuntimeError, match="configuration is invalid or unreadable"
        ):
            load_google_credentials(settings.model_copy(update=values))


@pytest.mark.asyncio
async def test_oauth_refresh_is_coalesced_and_host_paths_are_restricted(
    google_configuration, monkeypatch
):
    client = GoogleWallet(load_google_credentials())
    calls = 0

    def refresh():
        nonlocal calls
        calls += 1
        client.credentials.token = "test-token"
        client.credentials.expiry = datetime.now(timezone.utc).replace(
            tzinfo=None
        ) + timedelta(hours=1)

    monkeypatch.setattr(client, "_refresh", refresh)
    try:
        assert (
            await asyncio.gather(*[client._access_token() for _ in range(8)])
            == ["test-token"] * 8
        )
        assert calls == 1
        with pytest.raises(GoogleError, match="GOOGLE_INVALID_RESOURCE"):
            await client.request("GET", "https://untrusted.example")
    finally:
        await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["conflict", "lost_response", "wrong_class"])
async def test_google_recovers_an_existing_object_and_checks_its_mapping(
    google_configuration, failure
):
    identity = f"{ISSUER}.object-" + "a" * 32
    desired = {
        "id": identity,
        "classId": f"{ISSUER}.class-" + "b" * 32,
        "state": "ACTIVE",
        "barcode": {"type": "QR_CODE", "value": "c" * 32},
        "loyaltyPoints": {"label": "Points", "balance": {"string": str(2**63 - 1)}},
    }
    remote = {}
    sent = []

    def endpoint(request):
        sent.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json=remote) if remote else httpx.Response(404)
        assert request.method == "POST"
        remote.update(json.loads(request.content))
        if failure == "lost_response":
            raise httpx.ReadTimeout("synthetic timeout after create")
        if failure == "wrong_class":
            remote["classId"] = f"{ISSUER}.class-" + "d" * 32
        return httpx.Response(409)

    credentials = load_google_credentials()
    credentials.token = "synthetic"
    credentials.expiry = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(
        hours=1
    )
    client = GoogleWallet(credentials, transport=httpx.MockTransport(endpoint))
    try:
        if failure == "wrong_class":
            with pytest.raises(GoogleError, match="GOOGLE_RESOURCE_MISMATCH"):
                await client.synchronize("loyaltyObject", desired)
        else:
            if failure == "lost_response":
                with pytest.raises(GoogleError, match="GOOGLE_TRANSPORT"):
                    await client.synchronize("loyaltyObject", desired)
            assert await client.synchronize("loyaltyObject", desired) == desired
        assert sent == ["GET", "POST", "GET"]
    finally:
        await client.aclose()


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize("program_type", ["POINTS", "STAMPS"])
async def test_two_providers_follow_ledger_and_worker_claims_are_isolated(
    wallet_signer,
    google_browser,
    google_provider,
    google_configuration,
    factory,
    make_tenant,
    make_user,
    login,
    redis,
    monkeypatch,
    program_type,
):
    monkeypatch.setattr(settings, "APPLE_WALLET_BALANCE_NOTIFICATIONS", True)
    monkeypatch.setattr(settings, "GOOGLE_WALLET_BALANCE_NOTIFICATIONS", True)
    language = "en" if program_type == "POINTS" else "ar"
    tenant = await make_tenant()
    merchant, branches = tenant
    owner = await make_user("dual-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    monkeypatch.setattr(worker, "SessionLocal", factory)
    loyalty = f"{API}/my/loyalty"
    rewards = f"{API}/my/rewards"
    google_provider.normalize_object_label = True
    async with google_browser() as member, google_browser() as staff:
        await login(staff, owner.username)
        if program_type == "STAMPS":
            version = (await staff.get(f"{loyalty}/settings")).json()["version"]
            switched = await staff.post(
                f"{loyalty}/settings/program",
                json={"program_type": program_type, "expected_version": version},
            )
            assert switched.status_code == 200, switched.text
        await enroll(member, branches[0], language=language)
        await reviewed(member, google_provider, merchant)
        object_id = decode(
            await member.post(issue_path(merchant)), google_configuration
        )
        assert google_provider.objects[object_id]["loyaltyPoints"]["balance"] == {
            "string": "0"
        }
        if program_type == "STAMPS":
            assert ("PATCH", "loyaltyObject") not in google_provider.calls
        apple = await member.post(
            f"{API}/public/customers/apple-wallet/{merchant.slug}"
        )
        assert apple.status_code == 200
        google_provider.objects[object_id]["hasUsers"] = True
        with ZipFile(BytesIO(apple.content)) as package:
            original = json.loads(package.read("pass.json"))

        async def check_alert(expected, *parts):
            assert google_provider.balance_alerts[-1] == (
                object_id,
                {"string": str(expected)},
            )
            [detail] = google_provider.objects[object_id]["textModulesData"]
            response = await member.get(
                f"/apple-wallet/v1/passes/{original['passTypeIdentifier']}/{original['serialNumber']}",
                headers={
                    "Authorization": f"ApplePass {original['authenticationToken']}"
                },
            )
            assert response.is_success
            with ZipFile(BytesIO(response.content)) as package:
                metadata = json.loads(package.read("pass.json"))
                assert metadata["serialNumber"] == original["serialNumber"]
                field = metadata["storeCard"]["headerFields"][0]
                assert field["value"] == expected
                for locale in ("ar", "en"):
                    strings = package.read(f"{locale}.lproj/pass.strings").decode(
                        "utf-16"
                    )
                    message = next(
                        line
                        for line in strings.splitlines()
                        if field["changeMessage"] in line
                    )
                    assert message.count("%@") == 1
                    for part in parts:
                        assert part in message and part in detail["body"]
                    assert str(expected) in detail["body"]
            async with factory() as db:
                assert await db.scalar(select(func.count()).select_from(Campaign)) == 0

        async with factory.begin() as db:
            customer = (await db.scalars(select(Customer))).one()
            jobs = await worker._claim_jobs(db, google=True)
        for job in jobs:
            await worker._process_google(
                job, main.app.state.google_wallet, redis, asyncio.Event()
            )

        async def sync_balance(expected):
            async with factory.begin() as db:
                google_jobs = await worker._claim_jobs(db, google=True)
                apple_jobs = await worker._claim_jobs(db)
            assert len(google_jobs) == len(apple_jobs) == 1
            assert google_jobs[0].google_object_id and apple_jobs[0].pass_id
            await worker._process_google(
                google_jobs[0], main.app.state.google_wallet, redis, asyncio.Event()
            )
            async with factory.begin() as db:
                await worker._finish(db, apple_jobs[0], worker.Delivery())
            assert google_provider.objects[object_id]["loyaltyPoints"]["balance"][
                "string"
            ] == str(expected)

        branch = str(branches[0].id)
        amount = {
            "customer_id": str(customer.id),
            "branch_id": branch,
            "purchase_amount": "100",
        }
        preview = (await staff.post(f"{loyalty}/earn/preview", json=amount)).json()
        earning_body = {
            **amount,
            "settings_version": preview["settings_version"],
            "expected_balance_before": preview["balance_before"],
            "idempotency_key": str(uuid4()),
        }
        earned = await staff.post(f"{loyalty}/transactions", json=earning_body)
        assert earned.status_code == 201, earned.text
        await sync_balance(10)
        assert len(google_provider.balance_alerts) == 1
        await check_alert(
            10, "You earned 10 points" if language == "en" else "تمت إضافة 10 أختام"
        )
        assert (
            await staff.post(f"{loyalty}/transactions", json=earning_body)
        ).status_code == 201
        async with factory.begin() as db:
            assert not await worker._claim_jobs(db, google=True)
        if program_type == "STAMPS":
            small_purchase = {**amount, "purchase_amount": "1"}
            quote = (
                await staff.post(f"{loyalty}/earn/preview", json=small_purchase)
            ).json()
            assert quote["calculated_points"] == 0 and quote["balance_after"] == 10
            recorded = await staff.post(
                f"{loyalty}/transactions",
                json={
                    **small_purchase,
                    "settings_version": quote["settings_version"],
                    "expected_balance_before": quote["balance_before"],
                    "idempotency_key": str(uuid4()),
                },
            )
            assert recorded.status_code == 201, recorded.text
            async with factory.begin() as db:
                assert not await worker._claim_jobs(db, google=True)
                assert not await worker._claim_jobs(db)
            assert len(google_provider.balance_alerts) == 1
        reward = (
            await staff.post(
                rewards,
                json={
                    "name_ar": "اسم تجريبي",
                    "name_en": "Coffee",
                    "reward_type": "FREE_ITEM",
                    "points_required": 4,
                },
            )
        ).json()
        pick = {
            "customer_id": str(customer.id),
            "branch_id": branch,
            "reward_id": reward["id"],
        }
        quote = (await staff.post(f"{rewards}/redemptions/preview", json=pick)).json()
        redeemed = await staff.post(
            f"{rewards}/redemptions",
            json={
                **pick,
                **{
                    field: quote[field]
                    for field in (
                        "settings_version",
                        "reward_revision",
                        "balance_revision",
                    )
                },
                "idempotency_key": str(uuid4()),
            },
        )
        assert redeemed.status_code == 201, redeemed.text
        await sync_balance(6)
        assert len(google_provider.balance_alerts) == 2
        if language == "en":
            await check_alert(6, "Coffee", "4 points deducted")
        else:
            await check_alert(6, "اسم تجريبي", "خصم 4 أختام")
        for transaction, expected in ((redeemed, 10), (earned, 0)):
            reversal = await staff.post(
                f"{loyalty}/transactions/{transaction.json()['id']}/reversals",
                json={
                    "branch_id": branch,
                    "reason": "Verified reversal",
                    "idempotency_key": str(uuid4()),
                    **(
                        {"benefit_reversed_confirmed": True}
                        if transaction is redeemed
                        else {}
                    ),
                },
            )
            assert reversal.status_code == 201, reversal.text
            await sync_balance(expected)
            assert not google_provider.objects[object_id]["textModulesData"]
        assert (
            len(google_provider.balance_alerts) == 3
        )  # Fourth update synchronized silently.

        if program_type == "POINTS":
            preview = (await staff.post(f"{loyalty}/earn/preview", json=amount)).json()
            paid = await staff.post(
                f"{loyalty}/transactions",
                json={
                    **amount,
                    "settings_version": preview["settings_version"],
                    "expected_balance_before": preview["balance_before"],
                    "idempotency_key": str(uuid4()),
                },
            )
            assert paid.is_success
            await sync_balance(10)
            created = await staff.post(
                rewards,
                json={
                    "name_ar": "قسيمة",
                    "name_en": "Voucher",
                    "reward_type": "VOUCHER",
                    "points_required": 10,
                    "reward_value": "4",
                    "replace_active_reward_id": reward["id"],
                },
            )
            assert created.status_code == 201, created.text
            await sync_balance(10)
            assert len(google_provider.balance_alerts) == 3
            assert any(
                item.get("id") == "voucher-balance" and item["body"].startswith("4 ")
                for item in google_provider.objects[object_id]["textModulesData"]
            )
            response = await member.get(
                f"/apple-wallet/v1/passes/{original['passTypeIdentifier']}/{original['serialNumber']}",
                headers={
                    "Authorization": f"ApplePass {original['authenticationToken']}"
                },
            )
            with ZipFile(BytesIO(response.content)) as archive:
                updated = json.loads(archive.read("pass.json"))
                field = next(
                    row
                    for row in updated["storeCard"]["backFields"]
                    if row["key"] == "voucher-balance"
                )
                assert field["value"].startswith("4 ") and "changeMessage" not in field
                assert updated["serialNumber"] == original["serialNumber"]
            browser_card = await member.get(f"{API}/public/customers/wallet-session")
            assert browser_card.json()["voucher_balance"]["amount"] == "4"
            voucher = {**pick, "reward_id": created.json()["id"], "voucher_amount": "2"}
            quoted = (
                await staff.post(f"{rewards}/redemptions/preview", json=voucher)
            ).json()
            assert quoted["points_to_deduct"] == 5
            redemption = await staff.post(
                f"{rewards}/redemptions",
                json={
                    **voucher,
                    **{
                        key: quoted[key]
                        for key in (
                            "settings_version",
                            "reward_revision",
                            "balance_revision",
                        )
                    },
                    "idempotency_key": str(uuid4()),
                },
            )
            assert redemption.status_code == 201, redemption.text
            await sync_balance(5)
            detail = next(
                item
                for item in google_provider.objects[object_id]["textModulesData"]
                if item["id"] == "latest-transaction"
            )
            assert "2 " in detail["body"] and "5 points deducted" in detail["body"]
            assert "Balance: 5 points" in detail["body"]
            final_pass = await member.get(
                f"/apple-wallet/v1/passes/{original['passTypeIdentifier']}/{original['serialNumber']}",
                headers={
                    "Authorization": f"ApplePass {original['authenticationToken']}"
                },
            )
            with ZipFile(BytesIO(final_pass.content)) as archive:
                assert "voucher" in archive.read("en.lproj/pass.strings").decode(
                    "utf-16"
                )
            assert len(google_provider.balance_alerts) == 3


@pytest.mark.integration
@pytest.mark.asyncio
async def test_merchant_class_update_is_constant_with_many_objects(
    factory, make_tenant
):
    from time import perf_counter

    merchant, branches = await make_tenant()
    async with factory.begin() as db:
        await db.execute(
            text("""
            INSERT INTO google_wallet_classes (id, merchant_id, class_id)
            VALUES (gen_random_uuid(), :merchant, '12.class-' || repeat('a',32))
        """),
            {"merchant": merchant.id},
        )
        await db.execute(
            text("""
            INSERT INTO customers (id, merchant_id, registration_branch_id, full_name, phone)
            SELECT gen_random_uuid(), :merchant, :branch, 'Fixture', '+1202555' || lpad(n::text,4,'0')
            FROM generate_series(1, 1200) n
        """),
            {"merchant": merchant.id, "branch": branches[0].id},
        )
        await db.execute(
            text("""
            INSERT INTO google_wallet_objects (id, merchant_id, customer_id, object_id, class_ref)
            SELECT gen_random_uuid(), c.merchant_id, c.id, '12.object-' || replace(c.id::text,'-',''), w.id
            FROM customers c JOIN google_wallet_classes w ON w.merchant_id=c.merchant_id
            WHERE c.merchant_id=:merchant AND w.branch_id IS NULL
        """),
            {"merchant": merchant.id},
        )
    statements = []
    engine = factory.kw["bind"].sync_engine

    def capture(conn, cursor, statement, args, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    start = perf_counter()
    try:
        async with factory.begin() as db:
            await db.execute(
                update(Merchant)
                .where(Merchant.id == merchant.id)
                .values(description="Class-only change")
            )
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    elapsed = (perf_counter() - start) * 1000
    assert len(statements) == 1
    async with factory.begin() as db:
        assert await db.scalar(select(func.count()).select_from(WalletJob)) == 1
        assert (
            await db.scalar(
                select(func.count())
                .select_from(GoogleObject)
                .where(GoogleObject.update_tag != 1)
            )
            == 0
        )
        assert await db.scalar(select(GoogleClass.update_tag)) == 2
        plan = (
            (
                await db.execute(
                    text(
                        "EXPLAIN (ANALYZE, TIMING OFF, COSTS OFF) "
                        + worker._GOOGLE_CLAIM.text
                    ).bindparams(bindparam("lease", type_=Interval())),
                    {"batch_size": 8, "lease": worker._LEASE},
                )
            )
            .scalars()
            .all()
        )
    print(
        f"Google class scheduling with 1200 objects: {len(statements)} statement, {elapsed:.2f} ms"
    )
    print("Google claim plan\n" + "\n".join(plan))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("saved", "state", "new_points", "notify"),
    [
        (True, "ACTIVE", 11, True),
        (True, "ACTIVE", 10, False),
        (False, "ACTIVE", 11, False),
        (True, "INACTIVE", 11, False),
    ],
)
async def test_google_balance_alert_is_requested_only_for_saved_active_balance_changes(
    google_configuration,
    saved,
    state,
    new_points,
    notify,
):
    identity = f"{ISSUER}.object-" + "a" * 32
    current = {
        "id": identity,
        "classId": f"{ISSUER}.class-" + "b" * 32,
        "state": "ACTIVE",
        "hasUsers": saved,
        "barcode": {"type": "QR_CODE", "value": "c" * 32},
        "loyaltyPoints": {"label": "Points", "balance": {"int": 10}},
    }
    desired = {
        "id": identity,
        "classId": current["classId"],
        "state": state,
        "barcode": current["barcode"],
        "loyaltyPoints": {"label": "New label", "balance": {"int": new_points}},
    }
    patches = []

    def endpoint(request):
        if request.method == "PATCH":
            payload = json.loads(request.content)
            patches.append(payload)
            current.update(
                {
                    key: value
                    for key, value in payload.items()
                    if key != "notifyPreference"
                }
            )
        return httpx.Response(200, json=current)

    credentials = load_google_credentials()
    credentials.token = "synthetic"
    credentials.expiry = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(
        hours=1
    )
    client = GoogleWallet(credentials, transport=httpx.MockTransport(endpoint))
    try:
        await client.synchronize("loyaltyObject", desired, notify_balance=True)
        await client.synchronize("loyaltyObject", desired, notify_balance=True)
        assert len(patches) == 1
        assert patches[0].get("notifyPreference") == (
            "notifyOnUpdate" if notify else None
        )
    finally:
        await client.aclose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_google_wallet_issuance_distinguishes_rejection_provider_access_and_signing_failure(
    google_browser, google_provider, make_tenant, monkeypatch
):
    from google.auth import jwt as google_jwt

    from app.features.wallet import route as wallet_route

    merchant, branches = await make_tenant()
    diagnostics = []
    monkeypatch.setattr(
        wallet_route,
        "log_event",
        lambda _level, _event, **fields: diagnostics.append(fields),
    )
    async with google_browser() as member:
        assert (await enroll(member, branches[0])).status_code == 202
        await reviewed(member, google_provider, merchant)
        [remote] = list(google_provider.classes.values())
        remote["reviewStatus"] = "REJECTED"
        result = await member.post(issue_path(merchant))
        assert result.status_code == 409
        assert result.json()["detail"]["code"] == "GOOGLE_CLASS_REJECTED"
        assert diagnostics[-1] == {
            "reason": "GOOGLE_CLASS_REJECTED",
            "provider_status": None,
            "stage": "class_review",
        }
        assert not google_provider.objects
        remote["reviewStatus"] = "APPROVED"
        google_provider.failure = httpx.Response(
            403, json={"error": "private provider detail"}
        )
        result = await member.post(issue_path(merchant))
        assert result.status_code == 503
        assert result.json()["detail"]["code"] == "GOOGLE_WALLET_UNAVAILABLE"
        assert "private provider detail" not in result.text
        assert diagnostics[-1] == {
            "reason": "GOOGLE_ACCESS_DENIED",
            "provider_status": 403,
            "stage": "class_sync",
        }
        google_provider.failure = None

        def reject_signing(*_args, **_kwargs):
            raise ValueError("private signing detail")

        monkeypatch.setattr(google_jwt, "encode", reject_signing)
        result = await member.post(issue_path(merchant))
        assert result.status_code == 503
        assert "private signing detail" not in result.text
        assert diagnostics[-1] == {
            "reason": "GOOGLE_SAVE_SIGNING_FAILED",
            "provider_status": None,
            "stage": "save_jwt",
        }


@pytest.mark.integration
@pytest.mark.asyncio
async def test_google_stamps_update_existing_class_and_object_without_reenrollment(
    google_browser,
    google_provider,
    google_configuration,
    make_tenant,
    make_user,
    login,
    factory,
):
    google_provider.normalize_object_label = True
    tenant = await make_tenant()
    merchant, branches = tenant
    owner = await make_user(
        "google-stamp-owner", tenant=tenant, role=RoleName.MERCHANT_OWNER
    )
    async with google_browser() as admin, google_browser() as member:
        assert (await login(admin, owner.username)).status_code == 200
        assert (await enroll(member, branches[0])).status_code == 202
        await reviewed(member, google_provider, merchant)
        initial = decode(await member.post(issue_path(merchant)), google_configuration)
        class_id = google_provider.objects[initial]["classId"]
        assert google_provider.objects[initial]["loyaltyPoints"]["label"] == "Points"
        async with factory() as db:
            customer_id = await db.scalar(select(GoogleObject.customer_id))
        preference = await admin.put(
            f"{API}/my/customers/{customer_id}/proximity", json={"enabled": False}
        )
        assert preference.json() == {"enabled": False, "apple_update": "not_registered"}
        assert (
            decode(await member.post(issue_path(merchant)), google_configuration)
            == initial
        )
        assert google_provider.calls.count(("PATCH", "loyaltyObject")) == 0
        assert google_provider.calls.count(("PATCH", "loyaltyClass")) == 0
        path = f"{API}/my/loyalty/settings"
        version = (await admin.get(path)).json()["version"]
        switched = await admin.post(
            f"{path}/program",
            json={"program_type": "STAMPS", "expected_version": version},
        )
        assert switched.status_code == 200
        assert (
            decode(await member.post(issue_path(merchant)), google_configuration)
            == initial
        )
        assert (
            decode(await member.post(issue_path(merchant)), google_configuration)
            == initial
        )
        assert google_provider.calls.count(("PATCH", "loyaltyObject")) == 1
        [current] = list(google_provider.objects.values())
        assert current["classId"] == class_id
        assert current["state"] == "ACTIVE"
        assert current["loyaltyPoints"]["label"] == "Stamps"
        assert current["loyaltyPoints"]["balance"] == {"string": "0"}
        assert current["barcode"]["type"] == "QR_CODE"
        assert list(google_provider.classes) == [class_id]
        art_url = current["heroImage"]["sourceUri"]["uri"]
        assert art_url.endswith("-0") and "stamp-art" in art_url
        artwork = await member.get(urlsplit(art_url).path)
        assert artwork.status_code == 200 and artwork.content.startswith(b"\x89PNG")
        assert (await member.get(urlsplit(art_url).path[:-1] + "13")).status_code == 404
        restored = await admin.post(
            f"{path}/program",
            json={
                "program_type": "POINTS",
                "expected_version": switched.json()["version"],
            },
        )
        assert restored.status_code == 200, restored.text
        assert (
            decode(await member.post(issue_path(merchant)), google_configuration)
            == initial
        )
        assert current["classId"] == class_id
        assert current["loyaltyPoints"] == {
            "label": "Points",
            "balance": {"string": "0"},
        }
        assert google_provider.calls.count(("PATCH", "loyaltyObject")) == 2


@pytest.mark.parametrize(
    ("labels", "matches"),
    [
        pytest.param(
            {"localizedLabel": localized_string("Stamps", "الأختام")},
            True,
            id="localized-only",
        ),
        pytest.param(
            {"localizedLabel": localized_string("Points", "الأختام")},
            False,
            id="wrong-default",
        ),
        pytest.param(
            {"localizedLabel": localized_string("Stamps", "النقاط")},
            False,
            id="wrong-translation",
        ),
        pytest.param(
            {"localizedLabel": {"defaultValue": {"language": "en", "value": "Stamps"}}},
            False,
            id="missing-translation",
        ),
        pytest.param(
            {
                "label": "Points",
                "localizedLabel": localized_string("Stamps", "الأختام"),
            },
            False,
            id="conflicting-plain-label",
        ),
        pytest.param({}, False, id="missing-labels"),
    ],
)
def test_google_reconciles_only_the_confirmed_localized_label_representation(
    labels, matches
):
    desired = {
        "label": "Stamps",
        "localizedLabel": localized_string("Stamps", "الأختام"),
        "balance": {"string": "0"},
    }
    provider = {**labels, "balance": {"string": "0"}}
    changes = _differences(
        "loyaltyObject", {"loyaltyPoints": provider}, {"loyaltyPoints": desired}
    )
    assert changes == ({} if matches else {"loyaltyPoints": desired})


@pytest.mark.parametrize(
    "balance",
    [
        pytest.param(None, id="missing-balance"),
        pytest.param({"string": "1"}, id="different-balance"),
        pytest.param({"string": "0.0"}, id="decimal-string"),
        pytest.param({"int": 0}, id="alternate-integer"),
        pytest.param({"double": 0.0}, id="alternate-double"),
        pytest.param(
            {"string": "0", "money": {"micros": "0", "currencyCode": "USD"}},
            id="additional-money",
        ),
    ],
)
def test_google_does_not_coerce_or_discard_balance_variants(balance):
    labels = localized_string("Stamps", "الأختام")
    desired = {"label": "Stamps", "localizedLabel": labels, "balance": {"string": "0"}}
    provider = {"localizedLabel": labels}
    if balance is not None:
        provider["balance"] = balance
    assert _differences(
        "loyaltyObject", {"loyaltyPoints": provider}, {"loyaltyPoints": desired}
    ) == {"loyaltyPoints": desired}


@pytest.mark.asyncio
async def test_google_rejects_a_stale_loyalty_balance_after_patch_readback(
    google_configuration,
):
    labels = localized_string("Stamps", "الأختام")
    desired = {
        "id": f"{ISSUER}.object-" + "a" * 32,
        "classId": f"{ISSUER}.class-" + "b" * 32,
        "barcode": {"type": "QR_CODE", "value": "c" * 32},
        "loyaltyPoints": {
            "label": "Stamps",
            "localizedLabel": labels,
            "balance": {"string": "0"},
        },
    }
    provider = {
        **desired,
        "loyaltyPoints": {"localizedLabel": labels, "balance": {"string": "1"}},
    }
    methods = []

    def endpoint(request):
        methods.append(request.method)
        if request.method == "PATCH":
            assert json.loads(request.content) == {
                "loyaltyPoints": desired["loyaltyPoints"]
            }
        return httpx.Response(200, json=provider)

    credentials = load_google_credentials()
    credentials.token = "synthetic"
    credentials.expiry = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(
        hours=1
    )
    client = GoogleWallet(credentials, transport=httpx.MockTransport(endpoint))
    try:
        with pytest.raises(
            GoogleError, match="GOOGLE_RECONCILIATION_REQUIRED"
        ) as rejected:
            await client.synchronize("loyaltyObject", desired)
        assert rejected.value.differing_fields == ("loyaltyPoints",)
        assert methods == ["GET", "PATCH", "GET"]
    finally:
        await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("stored_update", [True, False])
async def test_google_patch_readback_checks_persisted_state_without_a_second_write(
    google_configuration, stored_update
):
    desired = {
        "id": f"{ISSUER}.class-" + "e" * 32,
        "programName": "Current loyalty program",
        "textModulesData": [
            {"id": "earning", "header": "Earning stamps", "body": "One stamp per visit"}
        ],
    }
    previous = {
        "id": desired["id"],
        "programName": "Previous loyalty program",
        "reviewStatus": "APPROVED",
    }
    stored = previous.copy()
    sent = []

    def endpoint(request):
        sent.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json=stored)
        assert request.method == "PATCH"
        patch = json.loads(request.content)
        assert patch["reviewStatus"] == "UNDER_REVIEW"
        if stored_update:
            stored.update(patch, reviewStatus="APPROVED")
        return httpx.Response(
            200, json={**previous, "programName": desired["programName"]}
        )

    credentials = load_google_credentials()
    credentials.token = "synthetic"
    credentials.expiry = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(
        hours=1
    )
    client = GoogleWallet(credentials, transport=httpx.MockTransport(endpoint))
    try:
        if stored_update:
            result = await client.synchronize("loyaltyClass", desired)
            assert result["id"] == previous["id"]
            assert result["textModulesData"] == desired["textModulesData"]
        else:
            with pytest.raises(
                GoogleError, match="GOOGLE_RECONCILIATION_REQUIRED"
            ) as rejected:
                await client.synchronize("loyaltyClass", desired)
            assert rejected.value.differing_fields == ("programName", "textModulesData")
        assert sent == ["GET", "PATCH", "GET"]
    finally:
        await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("explicit", [True, False])
async def test_google_alert_quota_fallback_preserves_modules_and_respects_other_throttling(
    google_configuration, explicit
):
    current = {
        "id": f"{ISSUER}.object-" + "c" * 32,
        "classId": f"{ISSUER}.class-" + "d" * 32,
        "state": "ACTIVE",
        "hasUsers": True,
        "barcode": {"type": "QR_CODE", "value": "fixture"},
        "textModulesData": [{"id": "other", "body": "Keep"}],
        "loyaltyPoints": {"balance": {"string": "0"}},
    }
    desired = {
        **current,
        "textModulesData": [{"id": "latest-transaction", "body": "Earned one point"}],
        "loyaltyPoints": {"balance": {"string": "1"}},
    }
    calls = []
    checks = []

    async def check():
        checks.append(True)

    def endpoint(request):
        if request.method == "PATCH":
            patch = json.loads(request.content)
            calls.append(patch)
            if "notifyPreference" in patch:
                reason = "QuotaExceededException" if explicit else "rateLimitExceeded"
                return httpx.Response(
                    429,
                    json={"error": {"errors": [{"reason": reason}]}},
                    headers={"Retry-After": "123"},
                )
            current.update(patch)
        return httpx.Response(200, json=current)

    credentials = load_google_credentials()
    credentials.token = "synthetic"
    credentials.expiry = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(
        hours=1
    )
    client = GoogleWallet(credentials, transport=httpx.MockTransport(endpoint))
    try:
        if explicit:
            for _ in range(2):
                await client.synchronize(
                    "loyaltyObject", desired, notify_balance=True, before_write=check
                )
            assert len(calls) == len(checks) == 2
            assert "notifyPreference" not in calls[-1]
            assert current["loyaltyPoints"] == desired["loyaltyPoints"]
            assert current["textModulesData"][0]["body"] == "Keep"
        else:
            with pytest.raises(GoogleError) as info:
                await client.synchronize(
                    "loyaltyObject", desired, notify_balance=True, before_write=check
                )
            assert (
                info.value.code == "GOOGLE_RATE_LIMIT" and info.value.retry_after == 123
            )
            assert len(calls) == 1
        assert calls[0]["notifyPreference"] == "notifyOnUpdate"
    finally:
        await client.aclose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_approach_allocation_and_removal_on_installed_cards(
    wallet_signer,
    google_browser,
    google_provider,
    google_configuration,
    factory,
    make_tenant,
    make_user,
    login,
):
    tenant = await make_tenant()
    merchant, branches = tenant
    owner = await make_user(
        "approach-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    points = [
        [
            {
                "latitude": round(31.7 + i / 100, 2),
                "longitude": round(35.1 + j / 10000, 5),
            }
            for j in range(10)
        ]
        for i in range(2)
    ]
    async with google_browser() as member, google_browser() as staff:
        await login(staff, owner.username)

        async def configure(i, count, radius=1000):
            response = await staff.patch(
                f"{API}/my/branches/{branches[i].id}",
                json={
                    **points[i][0],
                    "proximity_enabled": True,
                    "proximity_radius": radius,
                    "approach_locations": [
                        {**point, "label": "Private entry"}
                        for point in points[i][1:count]
                    ],
                    **(
                        {
                            "proximity_message_ar": "المدخل",
                            "proximity_message_en": "Entrance",
                        }
                        if i
                        else {}
                    ),
                },
            )
            assert response.status_code == 200, response.text

        for index in range(2):
            await configure(index, 10)
        assert (await enroll(member, branches[1])).status_code == 202
        await reviewed(member, google_provider, merchant)
        oid = decode(await member.post(issue_path(merchant)), google_configuration)
        cid = google_provider.objects[oid]["classId"]
        assert google_provider.classes[cid]["merchantLocations"] == [
            points[i][j] for j in range(5) for i in (0, 1)
        ]
        assert google_provider.objects[oid]["merchantLocations"] == [
            points[i][j] for j in range(5, 10) for i in (1, 0)
        ]
        google_provider.objects[oid]["hasUsers"] = True

        def check_pass(response, count, radius):
            assert response.status_code == 200
            with ZipFile(BytesIO(response.content)) as archive:
                assert archive.read("signature")
                card = json.loads(archive.read("pass.json"))
                assert "Private entry" not in str(card)
                assert card["maxDistance"] == radius
                assert [
                    {"latitude": p["latitude"], "longitude": p["longitude"]}
                    for p in card["locations"]
                ] == [points[i][j] for j in range(count) for i in (1, 0)]
                assert "Entrance" in archive.read("en.lproj/pass.strings").decode(
                    "utf-16"
                )
                ar = archive.read("ar.lproj/pass.strings").decode("utf-16")
                assert "المدخل" in ar and "بالقرب منك" in ar
                return card

        first = check_pass(
            await member.post(f"{API}/public/customers/apple-wallet/{merchant.slug}"),
            5,
            1000,
        )
        path = f"{first['passTypeIdentifier']}/{first['serialNumber']}"
        headers = {"Authorization": f"ApplePass {first['authenticationToken']}"}
        registration = await member.post(
            f"/apple-wallet/v1/devices/test-location/registrations/{path}",
            headers=headers,
            json={"pushToken": "ab" * 32},
        )
        assert registration.status_code == 201
        await configure(0, 2, 500)
        await configure(1, 2)
        async with factory() as db:
            jobs = list(
                await db.scalars(
                    select(WalletJob).where(WalletJob.status == JobStatus.PENDING)
                )
            )
            assert len(jobs) == 3
            assert sum(job.google_object_id is not None for job in jobs) == 1
        updated = check_pass(
            await member.get(f"/apple-wallet/v1/passes/{path}", headers=headers), 2, 500
        )
        assert first["serialNumber"] == updated["serialNumber"]
        assert first["authenticationToken"] == updated["authenticationToken"]
        assert (
            decode(await member.post(issue_path(merchant)), google_configuration) == oid
        )
        assert google_provider.objects[oid]["hasUsers"]
        assert google_provider.objects[oid]["classId"] == cid
        assert google_provider.classes[cid]["merchantLocations"] == [
            points[i][j] for j in range(2) for i in (0, 1)
        ]
        assert google_provider.objects[oid]["merchantLocations"] == []
        before = len(google_provider.calls)
        assert (
            decode(await member.post(issue_path(merchant)), google_configuration) == oid
        )
        assert not any(
            method in ("POST", "PATCH") for method, _ in google_provider.calls[before:]
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "body", "headers", "expected", "delay"),
    [
        (200, "[1]", {}, "GOOGLE_INVALID_RESPONSE", 30),
        (200, "invalid JSON", {}, "GOOGLE_INVALID_RESPONSE", 30),
        (
            400,
            '{"error":{"errors":[{"reason":"classNotApproved"}]}}',
            {},
            "GOOGLE_OBJECT_CLASS_UNAVAILABLE",
            None,
        ),
        (400, '{"error":{"errors":null}}', {}, "GOOGLE_OBJECT_REQUEST_REJECTED", None),
        (
            429,
            '{"error":{"status":"RESOURCE_EXHAUSTED"}}',
            {"Retry-After": "65"},
            "GOOGLE_RATE_LIMIT",
            65,
        ),
        (503, "unavailable", {"Retry-After": "not a date"}, "GOOGLE_UNAVAILABLE", 30),
        (401, "unauthorized", {}, "GOOGLE_OAUTH_REJECTED", None),
        (None, "", {}, "GOOGLE_TRANSPORT", 30),
    ],
)
async def test_google_object_failures_have_bounded_sanitized_retry_semantics(
    google_configuration, monkeypatch, status, body, headers, expected, delay
):
    refreshes = []
    methods = []

    async def access(rejected=None):
        refreshes.append(rejected)
        return "refreshed-fixture" if rejected else "initial-fixture"

    def provider(request):
        methods.append(request.method)
        if status is None:
            raise httpx.ReadTimeout("provider fixture payload")
        return httpx.Response(status, text=body, headers=headers)

    client = GoogleWallet(
        load_google_credentials(), transport=httpx.MockTransport(provider)
    )
    monkeypatch.setattr(client, "_access_token", access)
    try:
        with pytest.raises(GoogleError) as issue:
            await client.request(
                "PATCH", "loyaltyObject/12.object-fixture", {"state": "ACTIVE"}
            )
        assert str(issue.value) == expected
        assert issue.value.status == (status if status in (400, 401, 429, 503) else 0)
        assert issue.value.retry_after == delay
        assert refreshes == ([None, "initial-fixture"] if status == 401 else [None])
        assert methods == (["PATCH", "PATCH"] if status == 401 else ["PATCH"])
    finally:
        await client.aclose()

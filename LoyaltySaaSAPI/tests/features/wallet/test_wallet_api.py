import asyncio
import hashlib
import json
import subprocess
from io import BytesIO
from time import time
from uuid import uuid4
from zipfile import ZipFile

import pytest
import httpx
from cryptography.hazmat.primitives.serialization.pkcs7 import (
    load_der_pkcs7_certificates,
)
from PIL import Image
from sqlalchemy import event, func, select, update

from app.core.config import settings
from app.features.audit.model import AuditLog
from app.features.branches.model import Branch
from app.features.authorization.registry import CUSTOMERS_VIEW, RoleName
from app.features.customers.model import Customer
from app.features.customers.proof import PROOF_COOKIE, _cipher
from app.features.marketing import worker as campaign_worker
from app.features.marketing.model import Campaign
from app.features.wallet import worker as pass_worker
from app.features.subscriptions.model import Subscription
from app.features.subscriptions.transition import process_expirations
from app.features.wallet import branding
from app.features.wallet.model import (
    GoogleClass,
    GoogleObject,
    JobStatus,
    CardDesign,
    WalletDevice,
    WalletJob,
    WalletPass,
    WalletRegistration,
)
from app.shared.images import image_path

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
APPLE = "/apple-wallet/v1"
API = "/api/v1"
DESIGN = f"{API}/my/merchant/card-design"
CUSTOMERS = f"{API}/my/customers"
CONSUME = f"{API}/public/customers/recovery/consume"


async def enroll(client, branch, phone="+12025550143"):
    response = await client.post(
        f"{API}/public/customers/enroll/{branch.registration_code}",
        json={
            "full_name": "Wallet Member",
            "date_of_birth": "1990-02-28",
            "phone": phone,
        },
    )
    assert response.status_code == 202, response.text


async def issue(client, merchant):
    return await client.post(f"{API}/public/customers/apple-wallet/{merchant.slug}")


def package(response):
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/vnd.apple.pkpass"
    assert response.headers["cache-control"] == "no-store"
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="loyalty.pkpass"'
    )
    with ZipFile(BytesIO(response.content)) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    return json.loads(files["pass.json"]), files


def paths(metadata, device="fixture-device"):
    pass_type = metadata["passTypeIdentifier"]
    serial = metadata["serialNumber"]
    poll = f"{APPLE}/devices/{device}/registrations/{pass_type}"
    authorization = {"Authorization": f"ApplePass {metadata['authenticationToken']}"}
    return (
        poll,
        f"{poll}/{serial}",
        f"{APPLE}/passes/{pass_type}/{serial}",
        authorization,
    )


def image_file(color="cyan", dimensions=(128, 80)):
    output = BytesIO()
    Image.new("RGB", dimensions, color).save(output, "PNG")
    return {"file": ("../../unsafe-name.png", output.getvalue(), "image/png")}


async def recovery_link(client, customer_id):
    result = await client.post(
        f"{CUSTOMERS}/{customer_id}/recovery-links", json={"identity_verified": True}
    )
    assert result.status_code == 201, result.text
    return result.json()["recovery_url"].split("#token=", 1)[1]


@pytest.mark.parametrize("language", ["ar", "en"])
@pytest.mark.parametrize("proximity", [True, False])
async def test_registered_apple_pass_receives_a_real_offer_and_preserves_its_identity(
    wallet_browser,
    factory,
    make_tenant,
    make_user,
    login,
    monkeypatch,
    language,
    proximity,
):
    monkeypatch.setattr(settings, "APPLE_APNS_ENABLED", True)
    monkeypatch.setattr(settings, "APPLE_PROMOTIONAL_DELIVERY_ENABLED", True)
    monkeypatch.setattr(pass_worker, "SessionLocal", factory)
    tenant = await make_tenant()
    merchant, branches = tenant
    owner = await make_user(
        "apple-campaign", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    marketing = f"{API}/my/marketing"
    async with wallet_browser() as member, wallet_browser() as staff:
        await login(staff, owner.username)
        enrolled = await member.post(
            f"{API}/public/customers/enroll/{branches[0].registration_code}",
            json={
                "full_name": "Fixture Member",
                "phone": "+12025550143",
                "promotional_consent": True,
                "consent_language": language,
                "consent_version": "promotional-v1",
            },
        )
        assert enrolled.status_code == 202, enrolled.text
        initial, _ = package(await issue(member, merchant))
        _, registration, download, auth = paths(initial)
        assert (
            await member.post(registration, headers=auth, json={"pushToken": "b" * 64})
        ).status_code == 201
        if not proximity:
            async with factory() as db:
                customer_id = await db.scalar(select(Customer.id))
            result = await staff.put(
                f"{CUSTOMERS}/{customer_id}/proximity", json={"enabled": False}
            )
            assert result.json() == {"enabled": False, "apple_update": "queued"}
        draft = await staff.post(
            f"{marketing}/campaigns",
            json={
                "delivery_provider": "APPLE",
                "target_type": "ALL_CUSTOMERS",
                "title_en": "Weekend offer",
                "title_ar": "عرض نهاية الأسبوع",
                "message_en": "A bonus offer is available this weekend.",
                "message_ar": "عرض متاح في نهاية الأسبوع.",
            },
        )
        assert draft.status_code == 201, draft.text
        campaign = f"{marketing}/campaigns/{draft.json()['id']}"
        audience = (await staff.get(f"{campaign}/preview")).json()
        assert (
            audience["apple_registered_customers"]
            == audience["apple_marketing_eligible_customers"]
            == 1
        )
        assert audience["google_marketing_eligible_customers"] == 0
        assert (
            await staff.post(
                f"{campaign}/submit", json={"idempotency_key": str(uuid4())}
            )
        ).status_code == 202
        async with factory.begin() as db:
            assert await campaign_worker.start_due(db)
        async with factory.begin() as db:
            assert await campaign_worker.stage_apple_updates(db)
        async with factory.begin() as db:
            assert not await campaign_worker.stage_apple_updates(db)
            [claim] = await pass_worker._claim_jobs(db)

        def apns(request):
            assert json.loads(request.content) == {}
            return httpx.Response(200)

        async with httpx.AsyncClient(
            base_url="https://api.push.apple.com", transport=httpx.MockTransport(apns)
        ) as client:
            await pass_worker._process(
                claim, client, asyncio.Semaphore(1), asyncio.Event()
            )
        async with factory.begin() as db:
            await campaign_worker.complete_campaigns(db)
        delivered = (await staff.get(campaign)).json()
        assert delivered["status"] == "COMPLETED"
        assert delivered["apple"]["accepted"] == 1
        assert delivered["google"]["accepted"] == 0
        refreshed, files = package(await member.get(download, headers=auth))
        assert refreshed["serialNumber"] == initial["serialNumber"]
        assert refreshed["authenticationToken"] == initial["authenticationToken"]
        offer = next(
            field
            for field in refreshed["storeCard"]["backFields"]
            if field["key"] == "loyalty-offer"
        )
        assert offer["changeMessage"] == "%@"
        arabic = "عرض متاح في نهاية الأسبوع."
        english = "A bonus offer is available this weekend."
        expected, other = (arabic, english) if language == "ar" else (english, arabic)
        assert expected in offer["value"]
        assert other not in offer["value"]
        for locale in ("ar", "en"):
            assert other not in files[f"{locale}.lproj/pass.strings"].decode("utf-16")
        assert (
            refreshed["storeCard"]["headerFields"]
            == initial["storeCard"]["headerFields"]
        )
        withdrawal = await member.delete(
            f"{API}/public/customers/wallet-session/promotional-consent"
        )
        assert withdrawal.status_code == 204
        withdrawn, _ = package(await member.get(download, headers=auth))
        assert "loyalty-offer" not in {
            field["key"] for field in withdrawn["storeCard"]["backFields"]
        }
        assert withdrawn["serialNumber"] == initial["serialNumber"]


async def test_subscription_expiration_preserves_apple_protocol_tokens_and_blocks_recovery(
    wallet_browser,
    factory,
    make_tenant,
    make_user,
    login,
    purchase_after_trial,
):
    tenant = await make_tenant("Expiring Apple")
    merchant, branches = tenant
    owner = await make_user(
        "expiring-apple-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    admin = await make_user("expiring-apple-admin", role=RoleName.SUPER_ADMIN)
    async with (
        wallet_browser() as member,
        wallet_browser() as staff,
        wallet_browser() as platform,
    ):
        await login(staff, owner.username)
        await login(platform, admin.username)
        patch = await staff.patch(
            f"{API}/my/branches/{branches[0].id}",
            json={
                "latitude": 31.55,
                "longitude": 35.1,
                "proximity_enabled": True,
                "approach_locations": [{"latitude": 31.551, "longitude": 35.1}],
            },
        )
        assert patch.status_code == 200
        await enroll(member, branches[0])
        card, _ = package(await issue(member, merchant))
        async with factory() as db:
            customer_id = await db.scalar(
                select(Customer.id).where(Customer.merchant_id == merchant.id)
            )
        token = await recovery_link(staff, customer_id)
        poll, registration, download, auth = paths(card)
        registered = await member.post(
            registration, headers=auth, json={"pushToken": "a" * 64}
        )
        assert registered.status_code == 201
        previous = await member.get(download, headers=auth)
        async with factory.begin() as db:
            await db.execute(
                update(Subscription)
                .where(Subscription.merchant_id == merchant.id)
                .values(expires_at=func.clock_timestamp())
            )
        denied = await issue(member, merchant)
        assert (
            denied.status_code == 403
            and denied.json()["detail"]["code"] == "SUBSCRIPTION_EXPIRED"
        )
        assert (await member.post(CONSUME, json={"token": token})).status_code == 403
        restricted, _ = package(
            await member.get(
                download,
                headers={
                    **auth,
                    "If-Modified-Since": previous.headers["last-modified"],
                },
            )
        )
        assert restricted["voided"] and "locations" not in restricted
        assert (
            restricted["serialNumber"] == card["serialNumber"]
            and restricted["authenticationToken"] == card["authenticationToken"]
        )
        assert restricted["barcodes"] == card["barcodes"]
        async with factory.begin() as db:
            assert await process_expirations(db) == 1
        assert (await member.get(poll)).status_code == 200
        await purchase_after_trial(platform, merchant, branches[0])
        recovered, _ = package(await issue(member, merchant))
        assert (
            recovered["serialNumber"] == card["serialNumber"]
            and recovered["authenticationToken"] == card["authenticationToken"]
        )
        assert recovered["locations"] == card["locations"] and not recovered["voided"]


async def test_issuance_package_permanent_identity_and_privacy(
    wallet_browser, wallet_signer, factory, make_tenant, tmp_path
):
    merchant, branches = await make_tenant("Wallet Fixture")
    foreign, _ = await make_tenant()
    statements = []
    engine = factory.kw["bind"].sync_engine

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    async with wallet_browser() as customer, wallet_browser() as duplicate:
        assert (await issue(customer, merchant)).status_code == 401
        await enroll(customer, branches[0])
        await enroll(duplicate, branches[1])
        assert len(customer.cookies[PROOF_COOKIE]) == len(
            duplicate.cookies[PROOF_COOKIE]
        )
        assert (await issue(duplicate, merchant)).status_code == 401
        assert (await issue(customer, foreign)).status_code == 401
        first, second = await asyncio.gather(
            issue(customer, merchant), issue(customer, merchant)
        )
        metadata, files = package(first)
        assert package(second)[0] == metadata
        event.listen(engine, "before_cursor_execute", capture)
        try:
            assert package(await issue(customer, merchant))[0] == metadata
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert len(statements) == 5
        print(f"Wallet repeat issuance SQL statements: {len(statements)}")
        cipher = _cipher()
        plaintext = cipher.decrypt(customer.cookies[PROOF_COOKIE].encode())
        expired = cipher.encrypt_at_time(
            plaintext, int(time()) - settings.CUSTOMER_RECOVERY_TTL_SECONDS - 1
        ).decode()
        customer.cookies.set(PROOF_COOKIE, expired, path=f"{API}/public/customers")
        assert (await issue(customer, merchant)).status_code == 401
        customer.cookies.set(
            PROOF_COOKIE, "tampered-cookie", path=f"{API}/public/customers"
        )
        assert (await issue(customer, merchant)).status_code == 401
    async with factory() as db:
        wallet_pass = (await db.scalars(select(WalletPass))).one()
        customer = (await db.scalars(select(Customer))).one()
        assert wallet_pass.customer_id == customer.id
        assert wallet_pass.authentication_token != metadata["authenticationToken"]
        assert (
            wallet_signer.credentials.decrypt_token(
                wallet_pass.serial_number, wallet_pass.authentication_token
            )
            == metadata["authenticationToken"]
        )
    assert metadata["serialNumber"] == wallet_pass.serial_number
    assert metadata["passTypeIdentifier"] == settings.APPLE_PASS_TYPE_ID
    assert metadata["teamIdentifier"] == settings.APPLE_TEAM_ID
    assert metadata["organizationName"] == "Wallet Fixture"
    assert metadata["description"] == "Wallet Fixture Card"
    assert metadata["webServiceURL"] == settings.APPLE_WEB_SERVICE_URL
    assert metadata["storeCard"]["headerFields"][0]["value"] == 0
    assert metadata["barcodes"][0]["message"] == customer.loyalty_code
    assert metadata["barcodes"][0]["format"] == "PKBarcodeFormatQR"
    assert customer.phone not in files["pass.json"].decode()
    assert str(customer.id) not in files["pass.json"].decode()
    assert (
        f"https://frontend.example.test/rewards/{merchant.slug}"
        in files["pass.json"].decode()
    )
    rules = next(
        field
        for field in metadata["storeCard"]["backFields"]
        if field["key"] == "rules"
    )
    assert rules["value"] == "wallet.earning_rules"
    assert "10 ILS" in files["en.lproj/pass.strings"].decode("utf-16")
    rewards = next(
        field
        for field in metadata["storeCard"]["backFields"]
        if field["key"] == "rewards"
    )
    assert (
        rewards["attributedValue"] == f'<a href="{rewards["value"]}">View rewards</a>'
    )
    arabic = files["ar.lproj/pass.strings"].decode("utf-16")
    assert f'<a href=\\"{rewards["value"]}\\">عرض المكافآت</a>' in arabic
    assert set(files) == {
        "pass.json",
        "manifest.json",
        "signature",
        "icon.png",
        "icon@2x.png",
        "icon@3x.png",
        "en.lproj/pass.strings",
        "ar.lproj/pass.strings",
    }
    for scale, suffix in enumerate(("", "@2x", "@3x"), 1):
        with Image.open(BytesIO(files[f"icon{suffix}.png"])) as icon:
            assert icon.size == (29 * scale, 29 * scale)
    manifest = json.loads(files["manifest.json"])
    assert manifest == {
        name: hashlib.sha1(payload, usedforsecurity=False).hexdigest()
        for name, payload in files.items()
        if name not in {"manifest.json", "signature"}
    }
    certificates = load_der_pkcs7_certificates(files["signature"])
    assert set(certificates) == {
        wallet_signer.credentials.certificate,
        wallet_signer.credentials.intermediate,
    }
    for name, value in (
        ("root.pem", wallet_signer.root_pem),
        ("manifest", files["manifest.json"]),
        ("signature", files["signature"]),
    ):
        (tmp_path / name).write_bytes(value)
    verified = subprocess.run(
        [
            "openssl",
            "cms",
            "-verify",
            "-binary",
            "-inform",
            "DER",
            "-purpose",
            "any",
            "-CAfile",
            str(tmp_path / "root.pem"),
            "-content",
            str(tmp_path / "manifest"),
            "-in",
            str(tmp_path / "signature"),
        ],
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert verified.returncode == 0, verified.stderr.decode()
    assert verified.stdout == files["manifest.json"]


async def test_apple_wallet_localization_preserves_identity_and_queues_arabic_only_edits(
    wallet_browser,
    factory,
    make_tenant,
    make_user,
    login,
):
    tenant = await make_tenant("Legacy Card Shop")
    merchant, branches = tenant
    await make_user("localized-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    async with wallet_browser() as customer, wallet_browser() as owner:
        assert (await login(owner, "localized-owner")).status_code == 200
        await enroll(customer, branches[0])
        original, original_files = package(await issue(customer, merchant))
        member_field = original["storeCard"]["secondaryFields"][0]
        assert member_field["label"] == "wallet.member"
        assert '"wallet.member" = "Member";' in original_files[
            "en.lproj/pass.strings"
        ].decode("utf-16")
        assert '"wallet.member" = "العضو";' in original_files[
            "ar.lproj/pass.strings"
        ].decode("utf-16")
        assert original["storeCard"]["primaryFields"][0]["value"] != "wallet.card_title"
        assert (
            await owner.patch(DESIGN, json={"card_title_ar": "بطاقة"})
        ).status_code == 422
        title = {"card_title_ar": 'بطاقة "الولاء"', "card_title_en": "Loyalty Card"}
        assert (await owner.patch(DESIGN, json=title)).status_code == 200
        merchant_fields = {
            "name_ar": "متجر الولاء",
            "name_en": "Loyalty Shop",
            "description_ar": "وصف\nالمتجر",
            "description_en": "Shop details",
        }
        assert (
            await owner.patch(f"{API}/my/merchant", json=merchant_fields)
        ).status_code == 200
        first, files = package(await issue(customer, merchant))
        assert first["description"] == "Loyalty Card"
        assert first["organizationName"] == "Loyalty Shop"
        assert first["logoText"] == "Loyalty Shop"
        assert first["storeCard"]["primaryFields"][0]["value"] == "wallet.card_title"
        assert 'بطاقة \\"الولاء\\"' in files["ar.lproj/pass.strings"].decode("utf-16")
        assert "وصف\\nالمتجر" in files["ar.lproj/pass.strings"].decode("utf-16")
        assert '"wallet.card_title" = "Loyalty Card";' in files[
            "en.lproj/pass.strings"
        ].decode("utf-16")
        assert '"Loyalty Shop" = "متجر الولاء";' in files[
            "ar.lproj/pass.strings"
        ].decode("utf-16")
        manifest = json.loads(files["manifest.json"])
        for path in ("ar.lproj/pass.strings", "en.lproj/pass.strings"):
            assert (
                manifest[path]
                == hashlib.sha1(files[path], usedforsecurity=False).hexdigest()
            )
        async with factory() as db:
            first_tag = await db.scalar(select(WalletPass.update_tag))
        assert (
            await owner.patch(DESIGN, json={"card_title_ar": "بطاقة جديدة"})
        ).status_code == 200
        second, files = package(await issue(customer, merchant))
        assert "بطاقة جديدة" in files["ar.lproj/pass.strings"].decode("utf-16")
        for key in ("serialNumber", "authenticationToken", "barcodes"):
            assert second[key] == first[key] == original[key]
        async with factory() as db:
            assert await db.scalar(select(WalletPass.update_tag)) > first_tag
            assert await db.scalar(select(func.count()).select_from(WalletJob)) == 1


async def test_device_protocol_and_shared_registrations(
    wallet_browser, factory, make_tenant, caplog
):
    merchant, branches = await make_tenant()
    other, other_branches = await make_tenant()
    async with (
        wallet_browser() as one,
        wallet_browser() as two,
        wallet_browser() as apple,
    ):
        await enroll(one, branches[0])
        await enroll(two, other_branches[0])
        snapshot = await issue(one, merchant)
        first, _ = package(snapshot)
        second, _ = package(await issue(two, other))
        poll, registration, download, auth = paths(first)
        _, registration_two, _, auth_two = paths(second)
        _, another_device, _, _ = paths(first, "second-fixture-device")
        assert (await apple.get(poll)).status_code == 204
        assert (
            await apple.post(registration, json={"pushToken": "ab" * 32})
        ).status_code == 401
        assert (
            await apple.post(registration, json={"pushToken": "invalid"}, headers=auth)
        ).status_code == 400
        assert (
            await apple.get(
                download.replace(first["passTypeIdentifier"], "pass.invalid.type"),
                headers=auth,
            )
        ).status_code == 401
        assert (
            await apple.get(
                download.replace(first["serialNumber"], "a" * 32), headers=auth
            )
        ).status_code == 401
        assert (await apple.get(download, headers=auth_two)).status_code == 401
        engine = factory.kw["bind"].sync_engine
        statements = []

        def capture(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        event.listen(engine, "before_cursor_execute", capture)
        try:
            measured = await apple.post(
                registration, json={"pushToken": "ab" * 32}, headers=auth
            )
            assert measured.status_code == 201
            assert len(statements) == 5
            print(f"Wallet first device registration SQL statements: {len(statements)}")
            statements.clear()
            assert (await apple.get(poll)).json()["serialNumbers"] == [
                first["serialNumber"]
            ]
            assert len(statements) == 1
            print(f"Wallet updated-serial polling SQL statements: {len(statements)}")
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert (await apple.delete(registration, headers=auth)).status_code == 200
        responses = await asyncio.gather(
            *[
                apple.post(registration, json={"pushToken": "ab" * 32}, headers=auth)
                for _ in range(2)
            ]
        )
        assert sorted(response.status_code for response in responses) == [200, 201]
        assert (
            await apple.post(
                registration_two, json={"pushToken": "cd" * 32}, headers=auth_two
            )
        ).status_code == 201
        assert (
            await apple.post(
                another_device, json={"pushToken": "ef" * 32}, headers=auth
            )
        ).status_code == 201
        async with factory() as db:
            devices = list(await db.scalars(select(WalletDevice)))
            assert {device.push_token for device in devices} == {"cd" * 32, "ef" * 32}
            assert len(list(await db.scalars(select(WalletRegistration)))) == 3
        updates = (await apple.get(poll)).json()
        assert set(updates["serialNumbers"]) == {
            first["serialNumber"],
            second["serialNumber"],
        }
        assert (
            await apple.get(poll, params={"passesUpdatedSince": updates["lastUpdated"]})
        ).status_code == 204
        assert (
            await apple.get(poll, params={"passesUpdatedSince": str(2**63)})
        ).status_code == 400
        assert (
            await apple.get(
                download,
                headers={
                    **auth,
                    "If-Modified-Since": snapshot.headers["last-modified"],
                },
            )
        ).status_code == 304
        assert (
            await apple.get(download, headers={**auth, "If-Modified-Since": "invalid"})
        ).status_code == 200
        assert (
            await apple.post(
                f"{APPLE}/log", json={"logs": [auth["Authorization"], "ef" * 32]}
            )
        ).status_code == 200
        assert (
            await apple.post(f"{APPLE}/log", json={"logs": ["x" * 1025]})
        ).status_code == 400
        assert (
            await apple.post(f"{APPLE}/log", content=b"x" * 65537)
        ).status_code == 413
        assert auth["Authorization"] not in caplog.text and "ef" * 32 not in caplog.text
        for _ in range(2):
            assert (await apple.delete(registration, headers=auth)).status_code == 200
        current = (await apple.get(poll)).json()
        assert current["serialNumbers"] == [second["serialNumber"]]
        assert (
            await apple.delete(registration_two, headers=auth_two)
        ).status_code == 200
        assert (await apple.delete(another_device, headers=auth)).status_code == 200
        race_poll, first_race, _, _ = paths(first, "registration-cleanup-race")
        _, second_race, _, _ = paths(second, "registration-cleanup-race")
        assert (
            await apple.post(first_race, json={"pushToken": "1a" * 32}, headers=auth)
        ).status_code == 201
        removed, added = await asyncio.gather(
            apple.delete(first_race, headers=auth),
            apple.post(second_race, json={"pushToken": "2b" * 32}, headers=auth_two),
        )
        assert removed.status_code == 200 and added.status_code == 201
        assert (await apple.get(race_poll)).json()["serialNumbers"] == [
            second["serialNumber"]
        ]
        assert (await apple.delete(second_race, headers=auth_two)).status_code == 200
    async with factory() as db:
        assert not list(await db.scalars(select(WalletDevice)))
        assert len(list(await db.scalars(select(WalletPass)))) == 2


async def test_branding_public_rewards_support_and_rollback(
    wallet_browser,
    factory,
    make_tenant,
    make_user,
    login,
    monkeypatch,
    tmp_path,
):
    tenant = await make_tenant("Branding Shop")
    merchant, branches = tenant
    other = await make_tenant()
    await make_user("wallet-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    await make_user("wallet-other", role=RoleName.MERCHANT_OWNER, tenant=other)
    await make_user("wallet-admin", role=RoleName.SUPER_ADMIN)
    employee = await make_user("wallet-clerk", tenant=tenant)
    strip = f"{DESIGN}/strip-image"
    async with (
        wallet_browser() as owner,
        wallet_browser() as foreign,
        wallet_browser() as support,
        wallet_browser() as clerk,
        wallet_browser() as customer,
    ):
        for client, username in zip(
            (owner, foreign, support, clerk),
            ("wallet-owner", "wallet-other", "wallet-admin", "wallet-clerk"),
            strict=True,
        ):
            assert (await login(client, username)).status_code == 200
        assert (await owner.get(DESIGN)).json()["card_title"] == "Branding Shop Card"
        assert (
            await clerk.patch(
                DESIGN,
                json={"card_title_ar": "بطاقة المكافآت", "card_title_en": "Forbidden"},
            )
        ).status_code == 403
        for changes in (
            {"label_color": "bad"},
            {"card_title_en": " "},
            {"card_title_en": "X" * 81},
            {"card_title_en": None},
        ):
            assert (await owner.patch(DESIGN, json=changes)).status_code == 422
        await enroll(customer, branches[0])
        metadata, _ = package(await issue(customer, merchant))
        async with factory() as db:
            customer_id = (await db.scalars(select(WalletPass.customer_id))).one()
        assert (
            await owner.patch(
                DESIGN,
                json={
                    "card_title_ar": "بطاقة المكافآت",
                    "card_title_en": "Rewards Card",
                    "foreground_color": "#aBc123",
                },
            )
        ).status_code == 200
        assert (
            await owner.put(
                strip, files={"file": ("bad.png", b"definitely not PNG", "image/png")}
            )
        ).status_code == 422
        assert (
            await owner.put(strip, files=image_file(dimensions=(4097, 1)))
        ).status_code == 422
        assert (
            await owner.put(
                strip, files={"file": ("huge.png", b"x" * (4 * 1024 * 1024 + 1))}
            )
        ).status_code == 413
        assert (await owner.put(strip, files=image_file())).status_code == 200
        assert (
            await owner.put(f"{API}/my/merchant/logo", files=image_file("red"))
        ).status_code == 200
        assert (await foreign.get(strip)).status_code == 404
        assert (await support.get(f"{API}/merchants/{merchant.id}/card-design")).json()[
            "card_title"
        ] == "Rewards Card"
        assert (
            await support.get(f"{API}/merchants/{merchant.id}/card-design/strip-image")
        ).status_code == 200
        assert (await owner.get(f"{CUSTOMERS}/{customer_id}/wallet")).json()[
            "device_registration_reported"
        ] is False
        assert (await clerk.get(f"{CUSTOMERS}/{customer_id}/wallet")).status_code == 403
        assert (
            await owner.put(
                f"{API}/my/employees/{employee.id}/permissions",
                json={"permissions": [CUSTOMERS_VIEW]},
            )
        ).status_code == 200
        assert (await clerk.get(f"{CUSTOMERS}/{customer_id}/wallet")).status_code == 200
        assert (
            await foreign.get(f"{CUSTOMERS}/{customer_id}/wallet")
        ).status_code == 404
        assert (
            await support.get(
                f"{API}/merchants/{merchant.id}/customers/{customer_id}/wallet"
            )
        ).status_code == 200
        async with factory() as db:
            job = (await db.scalars(select(WalletJob))).one()
            assert job.pass_id == (await db.scalars(select(WalletPass.id))).one()
            before = (
                await db.scalars(
                    select(CardDesign.strip_image_path).where(
                        CardDesign.merchant_id == merchant.id
                    )
                )
            ).one()
        assert (await owner.put(strip, files=image_file("green"))).status_code == 200
        assert not image_path("wallet-strips", merchant.id, before).exists()
        metadata_now, files = package(await issue(customer, merchant))
        assert metadata_now["serialNumber"] == metadata["serialNumber"]
        assert metadata_now["foregroundColor"] == "rgb(171, 193, 35)"
        assert "strip@3x.png" in files and "logo@3x.png" in files
        with Image.open(BytesIO(files["strip@3x.png"])) as generated:
            assert generated.size == (1125, 369)
        with Image.open(BytesIO(files["logo.png"])) as generated:
            assert generated.getpixel((10, 10))[:3] == (255, 0, 0)
        original = (await owner.get(strip)).content
        with monkeypatch.context() as scoped:

            def fail(*_args, **_kwargs):
                raise RuntimeError("simulated audit failure")

            scoped.setattr(branding, "_audit", fail)
            assert (
                await owner.put(strip, files=image_file("orange"))
            ).status_code == 500
        assert (await owner.get(strip)).content == original
        assert (
            len(
                list(
                    (tmp_path / "uploads" / "wallet-strips" / merchant.id.hex).glob(
                        "*.png"
                    )
                )
            )
            == 1
        )
        assert (await owner.delete(strip)).status_code == 204
        assert (await owner.get(strip)).status_code == 404

        rewards_path = f"{API}/my/rewards"
        reward = (
            await owner.post(
                rewards_path,
                json={
                    "name_ar": "اسم تجريبي",
                    "name_en": "Public reward",
                    "reward_type": "FREE_ITEM",
                    "points_required": 1,
                },
            )
        ).json()
        assert (
            await owner.put(f"{rewards_path}/{reward['id']}/image", files=image_file())
        ).status_code == 200
        await owner.post(
            rewards_path,
            json={
                "name_ar": "اسم تجريبي",
                "name_en": "Hidden",
                "reward_type": "CUSTOM",
                "points_required": 3,
                "is_active": False,
            },
        )
        public_path = f"{API}/public/merchants/{merchant.slug}/rewards"
        listing = (await customer.get(public_path, params={"page_size": 1})).json()
        assert listing["total"] == 1 and len(listing["items"]) == 1
        item = listing["items"][0]
        assert (
            item["name"] == "Public reward"
            and "id" not in item
            and "merchant_id" not in item
        )
        assert (await customer.get(item["image_url"])).status_code == 200
        assert (
            await customer.get(item["image_url"].replace(merchant.slug, other[0].slug))
        ).status_code == 404
        assert (
            await owner.patch(
                f"{rewards_path}/{reward['id']}", json={"is_active": False}
            )
        ).status_code == 200
        assert (await customer.get(item["image_url"])).status_code == 404
    async with factory() as db:
        actions = set(await db.scalars(select(AuditLog.action)))
        assert {
            "wallet_design.support_view",
            "wallet_design.support_strip",
            "wallet_pass.support_view",
            "wallet_design.updated",
            "wallet_design.strip_replaced",
            "wallet_design.strip_removed",
        } <= actions


@pytest.mark.parametrize("proximity", [True, False])
@pytest.mark.parametrize("program_type", ["POINTS", "STAMPS"])
async def test_real_loyalty_operations_and_reactivation_preserve_pass(
    wallet_browser,
    factory,
    make_tenant,
    make_user,
    login,
    monkeypatch,
    proximity,
    program_type,
):
    monkeypatch.setattr(settings, "APPLE_WALLET_BALANCE_NOTIFICATIONS", True)
    tenant = await make_tenant("Loyalty Wallet")
    merchant, branches = tenant
    async with factory.begin() as db:
        branch = await db.get(Branch, branches[1].id)
        branch.latitude, branch.longitude = 31, 35
        branch.proximity_enabled = True
    await make_user("wallet-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    await make_user("wallet-platform", role=RoleName.SUPER_ADMIN)
    loyalty = f"{API}/my/loyalty"
    merchant_status = f"{API}/merchants/{merchant.id}/status"
    async with (
        wallet_browser() as staff,
        wallet_browser() as admin,
        wallet_browser() as member,
    ):
        assert (await login(staff, "wallet-owner")).status_code == 200
        assert (await login(admin, "wallet-platform")).status_code == 200
        if program_type == "STAMPS":
            settings_path = f"{loyalty}/settings"
            version = (await staff.get(settings_path)).json()["version"]
            changed = await staff.post(
                f"{settings_path}/program",
                json={"program_type": program_type, "expected_version": version},
            )
            assert changed.status_code == 200, changed.text
        await enroll(member, branches[0])
        initial = await issue(member, merchant)
        metadata, _ = package(initial)
        poll, registration, download, auth = paths(metadata)
        assert (
            await member.post(registration, json={"pushToken": "ab" * 32}, headers=auth)
        ).status_code == 201
        async with factory() as db:
            pass_id, customer_id = (
                await db.execute(select(WalletPass.id, WalletPass.customer_id))
            ).one()

        async def tag():
            async with factory() as db:
                return await db.scalar(
                    select(WalletPass.update_tag).where(WalletPass.id == pass_id)
                )

        async def balance():
            data, _ = package(await member.get(download, headers=auth))
            assert ("locations" in data) is proximity
            balance_field = data["storeCard"]["headerFields"][0]
            assert balance_field["label"] == f"wallet.{program_type.lower()}"
            assert balance_field["changeMessage"] == "wallet.balance_changed"
            return balance_field["value"]

        if not proximity:
            assert (
                await staff.put(
                    f"{CUSTOMERS}/{customer_id}/proximity",
                    json={"enabled": False},
                )
            ).status_code == 200
        old_tag = await tag()
        data = {
            "customer_id": str(customer_id),
            "branch_id": str(branches[0].id),
            "purchase_amount": "100",
        }
        preview = (await staff.post(f"{loyalty}/earn/preview", json=data)).json()
        payload = {
            **data,
            "settings_version": preview["settings_version"],
            "expected_balance_before": preview["balance_before"],
            "idempotency_key": str(uuid4()),
        }
        earning = await staff.post(f"{loyalty}/transactions", json=payload)
        assert earning.status_code == 201, earning.text
        assert await balance() == 10 and await tag() > old_tag
        earned_tag = await tag()
        assert (
            await staff.post(f"{loyalty}/transactions", json=payload)
        ).status_code == 201
        assert await tag() == earned_tag
        assert (
            await staff.post(
                f"{loyalty}/transactions", json={**payload, "purchase_amount": "-5"}
            )
        ).status_code == 422
        assert await tag() == earned_tag

        rewards = f"{API}/my/rewards"
        reward = (
            await staff.post(
                rewards,
                json={
                    "name_ar": "اسم تجريبي",
                    "name_en": "Coffee",
                    "reward_type": "FREE_ITEM",
                    "points_required": 6,
                },
            )
        ).json()
        select_reward = {
            "customer_id": str(customer_id),
            "branch_id": str(branches[0].id),
            "reward_id": reward["id"],
        }
        quote = (
            await staff.post(f"{rewards}/redemptions/preview", json=select_reward)
        ).json()
        redemption = await staff.post(
            f"{rewards}/redemptions",
            json={
                **select_reward,
                **{
                    key: quote[key]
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
        assert await balance() == 4 and await tag() > earned_tag
        redeemed_tag = await tag()
        for transaction, expected in ((redemption, 10), (earning, 0)):
            reverse = await staff.post(
                f"{loyalty}/transactions/{transaction.json()['id']}/reversals",
                json={
                    "branch_id": str(branches[0].id),
                    "reason": "Wallet fixture reversal",
                    "idempotency_key": str(uuid4()),
                    **(
                        {"benefit_reversed_confirmed": True}
                        if transaction is redemption
                        else {}
                    ),
                },
            )
            assert reverse.status_code == 201, reverse.text
            assert await balance() == expected
        assert await tag() > redeemed_tag
        assert (
            await member.get(
                download,
                headers={**auth, "If-Modified-Since": initial.headers["last-modified"]},
            )
        ).status_code == 200
        changed_tag = await tag()
        assert (
            await staff.patch(
                f"{loyalty}/settings", json={"allow_cross_branch_redemption": False}
            )
        ).status_code == 200
        assert await tag() == changed_tag
        assert (
            await staff.patch(f"{loyalty}/settings", json={"points_per_rule": 3})
        ).status_code == 200
        assert await tag() > changed_tag
        assert (
            await staff.patch(
                f"{CUSTOMERS}/{customer_id}", json={"full_name": "Updated Member"}
            )
        ).status_code == 200
        fields = package(await member.get(download, headers=auth))[0]["storeCard"][
            "secondaryFields"
        ]
        assert (
            next(field["value"] for field in fields if field["key"] == "customer")
            == "Updated Member"
        )

        assert (
            await member.post(
                CONSUME, json={"token": await recovery_link(staff, customer_id)}
            )
        ).status_code == 204
        assert (
            await staff.patch(
                f"{CUSTOMERS}/{customer_id}", json={"phone": "+12025550144"}
            )
        ).status_code == 200
        assert (await issue(member, merchant)).status_code == 401
        assert (
            await member.post(
                CONSUME, json={"token": await recovery_link(staff, customer_id)}
            )
        ).status_code == 204
        code = await recovery_link(staff, customer_id)
        for active in (False, True):
            result = await staff.put(
                f"{CUSTOMERS}/{customer_id}/status", json={"is_active": active}
            )
            assert result.status_code == 200
            assert (
                package(await member.get(download, headers=auth))[0]["voided"]
                is not active
            )
            assert (await issue(member, merchant)).status_code == 401
        assert (await member.post(CONSUME, json={"token": code})).status_code == 401
        assert (
            await member.post(
                CONSUME, json={"token": await recovery_link(staff, customer_id)}
            )
        ).status_code == 204
        old_proof = member.cookies[PROOF_COOKIE]
        code = await recovery_link(staff, customer_id)
        for active in (False, True):
            assert (
                await admin.put(merchant_status, json={"is_active": active})
            ).status_code == 200
            assert (
                package(await member.get(download, headers=auth))[0]["voided"]
                is not active
            )
            assert (await issue(member, merchant)).status_code == 401
        assert member.cookies[PROOF_COOKIE] == old_proof
        assert (await member.post(CONSUME, json={"token": code})).status_code == 401
        assert (await login(staff, "wallet-owner")).status_code == 200
        assert (
            await member.post(
                CONSUME, json={"token": await recovery_link(staff, customer_id)}
            )
        ).status_code == 204
        reissued, _ = package(await issue(member, merchant))
        assert reissued["serialNumber"] == metadata["serialNumber"]
        assert reissued["authenticationToken"] == metadata["authenticationToken"]
        assert reissued["barcodes"] == metadata["barcodes"]
        assert ("locations" in reissued) is proximity
        changed_tag = await tag()
        branch_status = (
            f"{API}/merchants/{merchant.id}/branches/{branches[0].id}/status"
        )
        assert (
            await admin.put(branch_status, json={"is_active": False})
        ).status_code == 200
        assert await tag() == changed_tag
        assert package(await member.get(download, headers=auth))[0]["voided"] is False
        assert (await member.get(poll)).json()["serialNumbers"] == [
            metadata["serialNumber"]
        ]
        assert (await staff.get(f"{CUSTOMERS}/{customer_id}/wallet")).json()[
            "device_registration_reported"
        ] is True
    async with factory() as db:
        assert len(list(await db.scalars(select(WalletJob)))) == 1


async def test_branch_branding_updates_only_matching_signed_apple_passes(
    wallet_browser, make_tenant, make_user, login, factory
):
    tenant = await make_tenant("Apple Branch Fixture")
    merchant, branches = tenant
    owner = await make_user(
        "apple-branch-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    endpoint = f"{API}/my/branches/{branches[0].id}/card-design"
    async with (
        wallet_browser() as first,
        wallet_browser() as second,
        wallet_browser() as staff,
    ):
        assert (await login(staff, owner.username)).is_success
        await enroll(first, branches[0])
        await enroll(second, branches[1], "+12025550144")
        original, _ = package(await issue(first, merchant))
        neighbor, _ = package(await issue(second, merchant))
        _, reg, download, auth = paths(original)
        assert (
            await first.post(reg, headers=auth, json={"pushToken": "a" * 64})
        ).status_code == 201
        old = await first.get(download, headers=auth)
        for color in ("#122334", "#344556"):
            saved = await staff.put(
                endpoint,
                data={"data": json.dumps({"background_color": color})},
                files={"logo": image_file()["file"]},
            )
            assert saved.status_code == 200, saved.text
        refreshed, assets = package(
            await first.get(
                download,
                headers={**auth, "If-Modified-Since": old.headers["last-modified"]},
            )
        )
        assert refreshed["backgroundColor"] == "rgb(52, 69, 86)"
        assert refreshed["serialNumber"] == original["serialNumber"]
        assert refreshed["authenticationToken"] == original["authenticationToken"]
        assert refreshed["barcodes"] == original["barcodes"]
        assert "logo.png" in assets and load_der_pkcs7_certificates(assets["signature"])
        unchanged, _ = package(await issue(second, merchant))
        assert unchanged["backgroundColor"] == neighbor["backgroundColor"]
        async with factory() as db:
            serials = (
                await db.scalars(
                    select(WalletPass.serial_number).join(
                        WalletJob, WalletJob.pass_id == WalletPass.id
                    )
                )
            ).all()
        assert serials == [original["serialNumber"]]


async def test_stamp_branch_art_and_public_program_preserve_wallet_identity(
    wallet_browser, make_tenant, make_user, login
):
    tenant = await make_tenant("Stamp Bakery")
    merchant, branches = tenant
    member_branch = branches[0]
    await make_user("stamp-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    design = f"{API}/my/branches/{member_branch.id}/card-design"
    async with (
        wallet_browser() as owner,
        wallet_browser() as customer,
        wallet_browser() as public,
    ):
        assert (await login(owner, "stamp-owner")).is_success
        await enroll(customer, member_branch)
        previous, _ = package(await issue(customer, merchant))
        settings_path = f"{API}/my/loyalty/settings"
        version = (await owner.get(settings_path)).json()["version"]
        result = await owner.post(
            f"{settings_path}/program",
            json={"program_type": "STAMPS", "expected_version": version},
        )
        assert result.is_success, result.text
        reward = await owner.post(
            f"{API}/my/rewards",
            json={
                "name_en": "Free bread",
                "name_ar": "خبز مجاني",
                "points_required": 10,
                "reward_type": "FREE_ITEM",
            },
        )
        assert reward.status_code == 201, reward.text

        style = {
            "icons": ["croissant", "stamp"],
            "earned_color": "#1E3A5F",
            "unearned_color": "#64748B",
            "visible_positions": 12,
            "background_color": "#F8FAFC",
            "border_color": "#94A3B8",
            "icon_size_percent": 72,
            "layout": "two_rows",
            "shape": "rounded_square",
            "spacing_percent": 25,
        }
        title = {"en": "Bakery rewards", "ar": "مكافآت المخبز"}
        original = image_file()
        saved = await owner.put(
            design,
            data={
                "data": json.dumps({"stamp_style": style, "notification_title": title})
            },
            files={"stamp": original["file"]},
        )
        assert saved.is_success, saved.text
        assert (
            saved.json()["stamp_style"] == style
            and saved.json()["stamp_threshold"] == 10
        )
        assert saved.json()["has_stamp_image"] is True
        assert saved.json()["notification_title"] == title
        assert (await owner.get(f"{design}/images/stamp")).headers[
            "content-type"
        ] == "image/png"
        proof_art = f"{API}/public/customers/wallet-session/design/stamp"
        assert (await public.get(proof_art)).status_code == 401
        assert (await customer.get(proof_art)).is_success
        session = (await customer.get(f"{API}/public/customers/wallet-session")).json()
        assert session["appearance"]["stamp_style"] == style
        assert session["program_type"] == "STAMPS"
        assert session["loyalty_code"] == previous["barcodes"][0]["message"]

        assert (
            await owner.put(f"{API}/my/merchant/logo", files=image_file("green"))
        ).is_success
        page = f"{API}/public/merchants/{merchant.slug}/program"
        result = await public.get(page, params={"page_size": 1})
        assert result.is_success, result.text
        info = result.json()
        assert info["name"] == merchant.name and info["program_type"] == "STAMPS"
        assert info["has_logo"] is True
        assert (await public.get(f"{page}/logo")).headers["content-type"] == "image/png"
        assert len(info["branches"]["items"]) == 1
        assert "registration_code" not in info["branches"]["items"][0]
        updated, assets = package(await issue(customer, merchant))
        assert previous["serialNumber"] == updated["serialNumber"]
        assert updated["organizationName"] == title["en"]
        assert updated["storeCard"]["primaryFields"] == []
        with Image.open(BytesIO(assets["strip@3x.png"])) as art:
            assert art.size == (1125, 369)
        assert updated["storeCard"]["headerFields"][0]["label"] == "wallet.stamps"


async def test_signed_new_and_registered_pass_use_both_configured_500m_branches(
    wallet_browser, factory, make_tenant
):
    merchant, branches = await make_tenant()
    async with wallet_browser() as member, wallet_browser() as second:
        await enroll(member, branches[0])
        initial, _ = package(await issue(member, merchant))
        poll, registration, download, auth = paths(initial)
        assert (
            await member.post(registration, json={"pushToken": "ab" * 32}, headers=auth)
        ).status_code == 201
        tag = (await member.get(poll)).json()["lastUpdated"]
        async with factory.begin() as db:
            for i, branch in enumerate(branches):
                await db.execute(
                    update(Branch)
                    .where(Branch.id == branch.id)
                    .values(
                        latitude=31 + i,
                        longitude=35,
                        proximity_enabled=True,
                        proximity_radius=500,
                    )
                )
        updated = await member.get(poll, params={"passesUpdatedSince": tag})
        assert updated.json()["serialNumbers"] == [initial["serialNumber"]]
        await enroll(second, branches[1], "+12025550144")
        for response in (
            await member.get(download, headers=auth),
            await issue(second, merchant),
        ):
            data, files = package(response)
            assert files["signature"]
            assert data["maxDistance"] == 500
            assert {
                (loc["latitude"], loc["longitude"]) for loc in data["locations"]
            } == {(31, 35), (32, 35)}


async def test_customer_proximity_updates_only_its_signed_apple_pass(
    wallet_browser, factory, make_tenant, make_user, login, monkeypatch
):
    monkeypatch.setattr(settings, "APPLE_APNS_ENABLED", True)
    monkeypatch.setattr(pass_worker, "SessionLocal", factory)
    tenant = await make_tenant("Nearby Fixture")
    foreign = await make_tenant("Other Merchant")
    merchant, branches = tenant
    branch_id = branches[0].id
    owner = await make_user(
        "proximity-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    outsider = await make_user(
        "proximity-outside", role=RoleName.MERCHANT_OWNER, tenant=foreign
    )
    employee = await make_user("proximity-employee", tenant=tenant)
    async with factory.begin() as db:
        branch = await db.get(Branch, branch_id)
        branch.latitude, branch.longitude = 31, 35
        branch.proximity_enabled = True
        branch.proximity_radius = 100
        branch.approach_locations = [{"latitude": 31.0005, "longitude": 35.0}]

    async with (
        wallet_browser() as staff,
        wallet_browser() as clerk,
        wallet_browser() as outside,
        wallet_browser() as first,
        wallet_browser() as second,
    ):
        for client, user in ((staff, owner), (clerk, employee), (outside, outsider)):
            assert (await login(client, user.username)).status_code == 200
        cards = []
        for index, client in enumerate((first, second)):
            await enroll(client, branches[0], f"+1202555015{index}")
            pass_data, _ = package(await issue(client, merchant))
            poll, registration, download, auth = paths(pass_data, f"proximity-{index}")
            assert (
                await client.post(
                    registration, headers=auth, json={"pushToken": str(index + 1) * 64}
                )
            ).status_code == 201
            assert len(pass_data["locations"]) == 2 and pass_data["maxDistance"] == 100
            cards.append((pass_data, poll, download, auth))

        async with factory.begin() as db:
            passes = (
                await db.scalars(select(WalletPass).order_by(WalletPass.created_at))
            ).all()
            a, b = passes
            shared = GoogleClass(
                merchant_id=merchant.id,
                class_id="12.class-" + "a" * 32,
                review_status="APPROVED",
            )
            db.add(shared)
            await db.flush()
            db.add_all(
                GoogleObject(
                    merchant_id=merchant.id,
                    class_ref=shared.id,
                    customer_id=card.customer_id,
                    object_id=f"12.object-{card.customer_id.hex}",
                    synced_tag=1,
                    has_users=True,
                )
                for card in passes
            )
        detail = f"{CUSTOMERS}/{a.customer_id}"
        endpoint = f"{detail}/proximity"

        async def state():
            response = await staff.get(
                detail, params={"include_proximity": True, "include_history": False}
            )
            assert response.status_code == 200, response.text
            return response.json()["proximity"]

        assert await state() == {"enabled": True, "apple_update": "idle"}
        assert (await outside.put(endpoint, json={"enabled": False})).status_code == 404
        assert (await clerk.put(endpoint, json={"enabled": False})).status_code == 403
        assert (
            await staff.put(
                endpoint,
                headers={"Origin": "https://untrusted.example"},
                json={"enabled": False},
            )
        ).status_code == 403
        for body in ({"enabled": "false"}, {"enabled": False, "phone": "+12025550164"}):
            assert (await staff.put(endpoint, json=body)).status_code == 422
        assert (
            await staff.put(
                f"{API}/my/employees/{employee.id}/permissions",
                json={"permissions": ["customers.update", "customers.view"]},
            )
        ).status_code == 200

        requests = await asyncio.gather(
            staff.put(endpoint, json={"enabled": False}),
            clerk.put(endpoint, json={"enabled": False}),
        )
        assert [response.json() for response in requests] == [
            {"enabled": False, "apple_update": "queued"},
            {"enabled": False, "apple_update": "queued"},
        ]
        assert await state() == {"enabled": False, "apple_update": "queued"}
        async with factory.begin() as db:
            actual_a = await db.get(WalletPass, a.id)
            actual_b = await db.get(WalletPass, b.id)
            assert actual_a.update_tag > a.update_tag
            assert actual_b.update_tag == b.update_tag
            assert (await db.scalars(select(WalletJob.pass_id))).all() == [a.id]
            assert await db.scalar(select(func.count()).select_from(Campaign)) == 0
            assert (
                await db.scalar(
                    select(func.count())
                    .select_from(AuditLog)
                    .where(AuditLog.action == "customer.proximity_changed")
                )
                == 1
            )
            objects = (await db.scalars(select(GoogleObject))).all()
            assert len(objects) == 2 and all(
                o.class_ref == shared.id and o.update_tag == 1 for o in objects
            )
            assert await db.scalar(select(GoogleClass.update_tag)) == shared.update_tag
            [claim] = await pass_worker._claim_jobs(db)

        baseline, _, download, auth = cards[0]
        disabled, files = package(await first.get(download, headers=auth))
        assert "locations" not in disabled and "maxDistance" not in disabled
        assert {
            k: v for k, v in baseline.items() if k not in {"locations", "maxDistance"}
        } == disabled
        assert files["signature"] and "pass.json" in json.loads(files["manifest.json"])
        assert (
            package(await second.get(cards[1][2], headers=cards[1][3]))[0]
            == cards[1][0]
        )

        # A provider failure leaves the preference committed and the same job retryable.
        async with httpx.AsyncClient(
            base_url="https://api.push.apple.com",
            transport=httpx.MockTransport(lambda request: httpx.Response(503)),
        ) as provider:
            await pass_worker._process(
                claim, provider, asyncio.Semaphore(1), asyncio.Event()
            )
        async with factory.begin() as db:
            retry = await db.scalar(select(WalletJob))
            assert retry.status == JobStatus.PENDING and retry.attempts == 1
            retry.next_attempt_at = func.clock_timestamp()
            await db.flush()
            [retry_claim] = await pass_worker._claim_jobs(db)
        assert await state() == {"enabled": False, "apple_update": "queued"}

        # Edit the eligible locations while disabled, then re-enable during an in-flight claim.
        branch_url = f"{API}/my/branches/{branch_id}"
        assert (
            await staff.patch(
                branch_url,
                json={
                    "latitude": 31.25,
                    "longitude": 35,
                    "approach_locations": [{"latitude": 31.2505, "longitude": 35}],
                },
            )
        ).status_code == 200
        assert (
            await staff.patch(
                f"{API}/my/branches/{branches[1].id}",
                json={
                    "latitude": 31.75,
                    "longitude": 35,
                    "approach_locations": [{"latitude": 31.7505, "longitude": 35}],
                    "google_proximity_enabled": True,
                    "apple_proximity_enabled": False,
                },
            )
        ).status_code == 200
        assert package(await issue(first, merchant))[0].get("locations") is None
        assert (
            await first.post(
                CONSUME, json={"token": await recovery_link(staff, a.customer_id)}
            )
        ).status_code == 204
        assert package(await issue(first, merchant))[0].get("locations") is None
        assert (await clerk.put(endpoint, json={"enabled": True})).json()["enabled"]

        def apns(request):
            assert json.loads(request.content) == {}
            return httpx.Response(200)

        async with httpx.AsyncClient(
            base_url="https://api.push.apple.com", transport=httpx.MockTransport(apns)
        ) as provider:
            await pass_worker._process(
                retry_claim, provider, asyncio.Semaphore(1), asyncio.Event()
            )
            async with factory.begin() as db:
                newest = await pass_worker._claim_jobs(db)
            assert any(
                row.pass_id == a.id and row.claimed_tag > retry_claim.claimed_tag
                for row in newest
            )
            for row in newest:
                await pass_worker._process(
                    row, provider, asyncio.Semaphore(1), asyncio.Event()
                )
        assert await state() == {"enabled": True, "apple_update": "processed"}
        restored = package(await first.get(download, headers=auth))[0]
        assert restored["serialNumber"] == baseline["serialNumber"]
        assert restored["authenticationToken"] == baseline["authenticationToken"]
        assert [item["latitude"] for item in restored["locations"]] == [31.25, 31.2505]

        async with factory.begin() as db:
            await db.execute(
                update(Subscription)
                .where(Subscription.merchant_id == merchant.id)
                .values(expires_at=func.clock_timestamp())
            )
        assert (await staff.put(endpoint, json={"enabled": False})).status_code == 403

import asyncio
from base64 import b64decode
from datetime import date
from time import time

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.features.authorization.registry import RoleName
from app.features.customers import enrollment, proof, rate_limit
from app.features.customers.model import Customer, CustomerMarketingConsent
from app.features.customers.proof import PROOF_COOKIE, resolve_customer_proof

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
PUBLIC = "/api/v1/public/customers/enroll"


async def test_public_duplicate_looks_like_new_enrollment_and_keeps_original_branch(
    browser, factory, make_tenant
):
    first, branches = await make_tenant("First")
    second, other_branches = await make_tenant("Second")
    profile = {
        "full_name": "Test Enrollment",
        "date_of_birth": "1990-02-28",
        "phone": "0599 123 456",
    }
    async with browser() as a, browser() as duplicate, browser() as b:
        info = await a.get(f"{PUBLIC}/{branches[0].registration_code}")
        assert info.json() == {
            "merchant_name": first.name,
            "merchant_name_ar": None,
            "merchant_name_en": None,
            "branch_name": branches[0].name,
            "branch_name_ar": None,
            "branch_name_en": None,
            "has_merchant_logo": False,
            "consent_version": "promotional-v1",
            "program_type": "POINTS",
        }
        first_result = await a.post(
            f"{PUBLIC}/{branches[0].registration_code}", json=profile
        )
        repeated = await duplicate.post(
            f"{PUBLIC}/{branches[1].registration_code}",
            json={
                "full_name": "Different Name",
                "date_of_birth": "1990-02-28",
                "phone": "+970599123456",
            },
        )
        foreign = await b.post(
            f"{PUBLIC}/{other_branches[0].registration_code}", json=profile
        )
        assert (
            first_result.status_code
            == repeated.status_code
            == foreign.status_code
            == 202
        )
        assert first_result.json() == repeated.json() == foreign.json()
        assert set(first_result.json()) == {"message"}
        assert (
            "HttpOnly" in first_result.headers["set-cookie"]
            and "no-store" in repeated.headers["cache-control"]
        )
        assert len(a.cookies[PROOF_COOKIE]) == len(duplicate.cookies[PROOF_COOKIE])
        context = await a.get("/api/v1/public/customers/wallet-session")
        assert context.status_code == 200
        card = context.json()
        assert card["merchant_slug"] == first.slug and card["points"] == "0"
        assert b64decode(card["qr_code_data_uri"].split(",", 1)[1]).startswith(
            b"\x89PNG"
        )
        assert not {"phone", "customer_id", "date_of_birth"}.intersection(card)
        assert card["promotional_consent"] is False
        assert "no-store" in context.headers["cache-control"]
        assert (
            await duplicate.get("/api/v1/public/customers/wallet-session")
        ).status_code == 401
    async with factory() as db:
        rows = {
            customer.merchant_id: customer
            for customer in await db.scalars(select(Customer))
        }
        assert len(rows) == 2
        assert rows[first.id].registration_branch_id == branches[0].id
        assert rows[first.id].full_name == "Test Enrollment"
        assert (
            await resolve_customer_proof(db, a.cookies[PROOF_COOKIE], first.id)
            == rows[first.id].id
        )
        assert (
            await resolve_customer_proof(db, duplicate.cookies[PROOF_COOKIE], first.id)
            is None
        )
        assert (
            await resolve_customer_proof(db, a.cookies[PROOF_COOKIE], second.id) is None
        )
        assert (
            await resolve_customer_proof(db, b.cookies[PROOF_COOKIE], second.id)
            == rows[second.id].id
        )


async def test_concurrent_public_registration_creates_exactly_one_customer(
    browser, factory, make_tenant
):
    merchant, branches = await make_tenant()
    async with browser() as one, browser() as two:
        results = await asyncio.gather(
            *[
                client.post(
                    f"{PUBLIC}/{branch.registration_code}",
                    json={
                        "full_name": "Concurrent",
                        "date_of_birth": "1990-02-28",
                        "phone": "0599123456",
                    },
                )
                for client, branch in zip((one, two), branches, strict=True)
            ]
        )
        assert [response.status_code for response in results] == [202, 202]
    async with factory() as db:
        rows = list(
            await db.scalars(
                select(Customer).where(Customer.merchant_id == merchant.id)
            )
        )
        assert len(rows) == 1
        proofs = [
            await resolve_customer_proof(db, client.cookies[PROOF_COOKIE], merchant.id)
            for client in (one, two)
        ]
        assert proofs.count(rows[0].id) == 1 and proofs.count(None) == 1


async def test_birth_date_and_consent_remain_private_and_withdrawal_uses_the_current_proof(
    browser, factory, make_tenant
):
    merchant, branches = await make_tenant("Consent program")
    other, other_branches = await make_tenant("Other program")
    wallet = "/api/v1/public/customers/wallet-session"
    withdraw = f"{wallet}/promotional-consent"
    data = {"full_name": "Fixture Member", "phone": "٠٥٩٩ ١٢٣ ٤٥٦"}
    async with browser() as member, browser() as foreign, browser() as duplicate:
        url = f"{PUBLIC}/{branches[0].registration_code}"
        for invalid in ("", "2001-02-29", "9999-12-31", 0, "2004-02-29T00:00:00Z"):
            result = await member.post(url, json={**data, "date_of_birth": invalid})
            assert result.status_code == 422 and "date_of_birth" in result.text
        data["date_of_birth"] = "2004-02-29"
        assert (
            await member.post(
                url,
                json={**data, "promotional_consent": True, "consent_language": "en"},
            )
        ).status_code == 202
        assert (
            await foreign.post(
                f"{PUBLIC}/{other_branches[0].registration_code}",
                json={**data, "promotional_consent": True},
            )
        ).status_code == 202
        assert (await duplicate.post(url, json=data)).status_code == 202
        assert (await duplicate.delete(withdraw)).status_code == 401
        assert (await member.get(wallet)).json()["promotional_consent"] is True
        assert (
            await member.delete(
                withdraw, headers={"Origin": "https://untrusted.example"}
            )
        ).status_code == 403
        assert (
            await member.request(
                "DELETE", withdraw, json={"merchant_id": str(other.id)}
            )
        ).status_code == 422
        assert (await member.delete(withdraw)).status_code == 204
        assert (await member.delete(withdraw)).status_code == 204
        assert (await member.get(wallet)).json()["promotional_consent"] is False
        assert (await foreign.get(wallet)).json()["promotional_consent"] is True
    async with factory() as db:
        rows = (
            await db.execute(
                select(Customer, CustomerMarketingConsent).join(
                    CustomerMarketingConsent,
                    CustomerMarketingConsent.customer_id == Customer.id,
                )
            )
        ).all()
        assert len(rows) == 2
        for customer, preference in rows:
            assert (
                customer.date_of_birth == date(2004, 2, 29)
                and customer.phone == "+970599123456"
            )
            assert (
                preference.granted
                and preference.terms_version == "promotional-v1"
                and preference.recorded_at.tzinfo
            )
            if customer.merchant_id == merchant.id:
                assert (
                    preference.language == "en"
                    and preference.withdrawn_at >= preference.recorded_at
                )
            else:
                assert preference.language == "ar" and preference.withdrawn_at is None


async def test_customer_proof_expiry_tampering_and_profile_revocation(
    browser, factory, make_tenant, make_user, login
):
    tenant = await make_tenant()
    merchant, branches = tenant
    owner = await make_user("proof-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    async with browser() as staff, browser() as customer:
        assert (await login(staff, owner.username)).status_code == 200
        registered = await customer.post(
            f"{PUBLIC}/{branches[0].registration_code}",
            json={
                "full_name": "Proof customer",
                "date_of_birth": "1990-02-28",
                "phone": "+12025550143",
            },
        )
        assert registered.status_code == 202
        token = customer.cookies[PROOF_COOKIE]
        cipher = proof._cipher()
        plaintext = cipher.decrypt(token.encode())
        expired = cipher.encrypt_at_time(
            plaintext, int(time()) - settings.CUSTOMER_RECOVERY_TTL_SECONDS - 1
        ).decode()
        tampered = token[:30] + ("A" if token[30] != "A" else "B") + token[31:]
        async with factory() as db:
            customer_id = await resolve_customer_proof(db, token, merchant.id)
            assert customer_id is not None
            assert await resolve_customer_proof(db, token, merchant.id) == customer_id
            assert await resolve_customer_proof(db, expired, merchant.id) is None
            assert await resolve_customer_proof(db, tampered, merchant.id) is None
        response = await staff.patch(
            f"/api/v1/my/customers/{customer_id}", json={"phone": "+12025550144"}
        )
        assert response.status_code == 200
        async with factory() as db:
            assert await resolve_customer_proof(db, token, merchant.id) is None


async def test_enrollment_rechecks_deactivation_after_rate_limit_io(
    browser, factory, make_tenant, make_user, login, monkeypatch
):
    merchant, branches = await make_tenant()
    platform = await make_user("enrollment-admin", role=RoleName.SUPER_ADMIN)
    entered, release = asyncio.Event(), asyncio.Event()
    limiter = enrollment.limit_request

    async def pause(redis, operation, identifier, maximum, window_seconds):
        await limiter(redis, operation, identifier, maximum, window_seconds)
        entered.set()
        await asyncio.wait_for(release.wait(), 5)

    monkeypatch.setattr(enrollment, "limit_request", pause)
    async with browser() as admin, browser() as public:
        assert (await login(admin, platform.username)).status_code == 200
        async with asyncio.TaskGroup() as tasks:
            request = tasks.create_task(
                public.post(
                    f"{PUBLIC}/{branches[0].registration_code}",
                    json={
                        "full_name": "Interrupted enrollment",
                        "date_of_birth": "1990-02-28",
                        "phone": "+12025550143",
                    },
                )
            )
            try:
                await asyncio.wait_for(entered.wait(), 5)
                status = await asyncio.wait_for(
                    admin.put(
                        f"/api/v1/merchants/{merchant.id}/status",
                        json={"is_active": False},
                    ),
                    5,
                )
                assert status.status_code == 200
            finally:
                release.set()
        assert request.result().status_code == 404
    async with factory() as db:
        assert (
            await db.scalar(
                select(Customer.id).where(Customer.merchant_id == merchant.id)
            )
            is None
        )


async def test_branch_qr_stability_scope_and_disabled_enrollment(
    browser, make_tenant, make_user, login
):
    tenant, other = await make_tenant(), await make_tenant()
    merchant, branches = tenant
    _, foreign_branches = other
    await make_user("platform", role=RoleName.SUPER_ADMIN)
    await make_user("owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    await make_user("employee", tenant=tenant)
    qr = f"/api/v1/my/branches/{branches[0].id}/registration"
    public = f"{PUBLIC}/{branches[0].registration_code}"
    async with (
        browser() as admin,
        browser() as owner,
        browser() as employee,
        browser() as anonymous,
    ):
        for client, username in (
            (admin, "platform"),
            (owner, "owner"),
            (employee, "employee"),
        ):
            assert (await login(client, username)).status_code == 200
        assert (await employee.get(qr)).status_code == 403
        assert (
            await owner.get(
                f"/api/v1/my/branches/{foreign_branches[0].id}/registration"
            )
        ).status_code == 404
        before = (await owner.get(qr)).json()
        assert before["url"].endswith(f"/enroll/{branches[0].registration_code}")
        assert b64decode(before["qr_code_data_uri"].split(",", 1)[1]).startswith(
            b"\x89PNG"
        )
        assert (
            await owner.patch(
                "/api/v1/my/merchant",
                json={"name_ar": "المتجر الجديد", "name_en": "Renamed Merchant"},
            )
        ).status_code == 200
        assert (
            await owner.patch(
                f"/api/v1/my/branches/{branches[0].id}",
                json={"name_ar": "الفرع الجديد", "name_en": "Renamed Branch"},
            )
        ).status_code == 200
        assert (await owner.get(qr)).json() == before
        assert (await anonymous.get(public)).json() == {
            "merchant_name": "Renamed Merchant",
            "merchant_name_ar": "المتجر الجديد",
            "merchant_name_en": "Renamed Merchant",
            "branch_name": "Renamed Branch",
            "branch_name_ar": "الفرع الجديد",
            "branch_name_en": "Renamed Branch",
            "has_merchant_logo": False,
            "consent_version": "promotional-v1",
            "program_type": "POINTS",
        }
        branch_status = (
            f"/api/v1/merchants/{merchant.id}/branches/{branches[0].id}/status"
        )
        assert (
            await admin.put(branch_status, json={"is_active": False})
        ).status_code == 200
        assert (await anonymous.get(public)).status_code == 404
        data = {
            "full_name": "Registration",
            "date_of_birth": "1990-02-28",
            "phone": "+970599123456",
        }
        assert (await anonymous.post(public, json=data)).status_code == 404
        assert (
            await admin.put(branch_status, json={"is_active": True})
        ).status_code == 200
        assert (
            await admin.put(
                f"/api/v1/merchants/{merchant.id}/status", json={"is_active": False}
            )
        ).status_code == 200
        assert (await anonymous.post(public, json=data)).status_code == 404
        assert (await anonymous.get(f"{PUBLIC}/{'0' * 32}")).status_code == 404


async def test_public_rate_limit_origin_and_body_validation(
    browser, make_tenant, monkeypatch
):
    _, branches = await make_tenant()
    monkeypatch.setitem(rate_limit._PUBLIC_LIMITS, "enrollment_page", 1)
    monkeypatch.setitem(rate_limit._PUBLIC_LIMITS, "enrollment_submit", 3)
    monkeypatch.setitem(rate_limit._PUBLIC_LIMITS, "wallet_session", 1)
    url = f"{PUBLIC}/{branches[0].registration_code}"
    async with browser() as client:
        assert (await client.get(url)).status_code == 200
        throttled = await client.get(url)
        assert (
            throttled.status_code == 429 and int(throttled.headers["Retry-After"]) > 0
        )
        assert (await client.post(url, content=b"x" * 65537)).status_code == 413
        assert (
            await client.post(
                url,
                json={
                    "full_name": " Test ",
                    "date_of_birth": "1990-02-28",
                    "phone": "invalid",
                },
            )
        ).status_code == 422
        assert (
            await client.post(
                url,
                json={
                    "full_name": "Test",
                    "date_of_birth": "1990-02-28",
                    "phone": "0599123456",
                },
                headers={"Origin": "https://untrusted.example"},
            )
        ).status_code == 403
        assert (
            await client.post(
                url,
                json={
                    "full_name": "Test",
                    "date_of_birth": "1990-02-28",
                    "phone": "0599123456",
                    "is_active": False,
                },
            )
        ).status_code == 422
        assert (
            await client.post(
                url,
                json={
                    "full_name": "Test",
                    "date_of_birth": "1990-02-28",
                    "phone": "0599123456",
                },
            )
        ).status_code == 429
        session_url = "/api/v1/public/customers/wallet-session"
        assert (await client.get(session_url)).status_code == 401
        assert (await client.get(session_url)).status_code == 429


async def test_public_enrollment_can_omit_birth_date(browser, factory, make_tenant):
    merchant, branches = await make_tenant()
    async with browser() as member:
        result = await member.post(
            f"{PUBLIC}/{branches[0].registration_code}",
            json={
                "full_name": "Optional Birthday",
                "phone": "+12025550192",
            },
        )
        assert result.status_code == 202, result.text
    async with factory() as db:
        customer = await db.scalar(
            select(Customer).where(Customer.merchant_id == merchant.id)
        )
        assert customer is not None and customer.date_of_birth is None

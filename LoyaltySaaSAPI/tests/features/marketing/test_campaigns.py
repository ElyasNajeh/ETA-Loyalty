import asyncio
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from time import perf_counter
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import IntegrityError

from app.core.business_time import BUSINESS_ZONE
from app.core.config import settings
from app.features.authorization.registry import RoleName
from app.features.customers.model import Customer, CustomerMarketingConsent
from app.features.loyalty.model import EarningMode, LoyaltySettings
from app.features.marketing import service, worker
from app.features.marketing.model import (
    Campaign,
    CampaignRecipient,
    CampaignStatus,
    RecipientStatus,
    TargetType,
)
from app.features.marketing.provider import Outcome, send_message
from app.features.marketing.schema import AudienceFilters, CampaignFilters
from app.features.rewards.model import Reward, RewardType
from app.features.wallet.google import GoogleError
from app.features.wallet.model import GoogleClass, GoogleObject

ROOT = "/api/v1/my/marketing"
pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


def content(**changes):
    return {
        "title_ar": "عرض تجريبي",
        "title_en": "Weekend offer",
        "message_ar": "رسالة تجريبية",
        "message_en": "A loyalty offer for this weekend.",
        "target_type": "ALL_CUSTOMERS",
        **changes,
    }


async def customer(client, branch_id, phone):
    response = await client.post(
        "/api/v1/my/customers",
        json={
            "full_name": "Synthetic Member",
            "date_of_birth": "1990-02-28",
            "registration_branch_id": str(branch_id),
            "phone": phone,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def draft(client, **changes):
    response = await client.post(f"{ROOT}/campaigns", json=content(**changes))
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def test_campaign_targeting_permissions_preview_and_history(
    browser, factory, make_tenant, make_user, login
):
    tenant = await make_tenant("Campaign Shop")
    merchant, branches = tenant
    foreign = await make_tenant()
    owner = await make_user("promo-owner", tenant=tenant, role=RoleName.MERCHANT_OWNER)
    other = await make_user("promo-other", tenant=foreign, role=RoleName.MERCHANT_OWNER)
    employee = await make_user("promo-employee", tenant=tenant)
    admin = await make_user("promo-admin", role=RoleName.SUPER_ADMIN)
    support = f"/api/v1/merchants/{merchant.id}/marketing"
    async with (
        browser() as staff,
        browser() as clerk,
        browser() as platform,
        browser() as outsider,
    ):
        for client, actor in (
            (staff, owner),
            (clerk, employee),
            (platform, admin),
            (outsider, other),
        ):
            assert (await login(client, actor.username)).status_code == 200
        one = await customer(staff, branches[0].id, "+12025550151")
        two = await customer(staff, branches[1].id, "+12025550152")
        three = await customer(staff, branches[0].id, "+12025550153")
        unrelated = await customer(outsider, foreign[1][0].id, "+12025550154")
        assert (
            await staff.put(
                f"/api/v1/my/customers/{three}/status", json={"is_active": False}
            )
        ).status_code == 200
        assert (await staff.get(f"{ROOT}/policy")).json()["remaining_today"] == 3
        assert (
            await staff.patch(f"{support}/policy", json={"marketing_daily_limit": 900})
        ).status_code == 403
        assert (await clerk.get(f"{ROOT}/campaigns")).status_code == 403
        assert (
            await platform.post(f"{support}/campaigns", json=content())
        ).status_code == 405
        assert (
            await staff.post(
                f"{ROOT}/campaigns",
                headers={"Origin": "https://cross-site.example"},
                json=content(),
            )
        ).status_code == 403
        for override in (
            {"title_en": " "},
            {"message_en": "x" * 501},
            {"link": "javascript:alert(1)"},
            {"link": "https://name:password@example.test"},
            {"link": "https://example.test/\x00"},
            {"target_type": "SELECTED_CUSTOMERS"},
            {"target_branch_id": str(branches[0].id)},
            {"status": "SENDING"},
        ):
            assert (
                await staff.post(f"{ROOT}/campaigns", json=content(**override))
            ).status_code == 422
        assert (
            await staff.post(
                f"{ROOT}/campaigns",
                json=content(
                    target_type="BY_BRANCH",
                    target_branch_id=str(foreign[1][0].id),
                ),
            )
        ).status_code == 404
        assert (
            await staff.post(
                f"{ROOT}/campaigns",
                json=content(
                    target_type="SELECTED_CUSTOMERS",
                    selected_customer_ids=[unrelated],
                ),
            )
        ).status_code == 404

        first = await draft(staff)
        branch_campaign = await draft(
            staff, target_type="BY_BRANCH", target_branch_id=str(branches[0].id)
        )
        selection = await draft(
            staff,
            target_type="SELECTED_CUSTOMERS",
            selected_customer_ids=[one, one, two, three],
        )
        assert (await outsider.get(f"{ROOT}/campaigns/{selection}")).status_code == 404
        for campaign_id, count in ((first, 2), (branch_campaign, 1), (selection, 2)):
            estimate = (
                await staff.get(f"{ROOT}/campaigns/{campaign_id}/preview")
            ).json()
            assert (
                estimate["targeted_customers"] == count
                and estimate["google_marketing_eligible_customers"] == 0
            )
        async with factory() as db:
            rows = list(await db.scalars(select(CampaignRecipient)))
            assert len(rows) == 3 and all(row.google_status is None for row in rows)

        future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        previous = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        submission = {"idempotency_key": str(uuid4()), "scheduled_at": future}
        assert (
            await staff.post(
                f"{ROOT}/campaigns/{first}/submit",
                json={**submission, "scheduled_at": previous},
            )
        ).status_code == 422
        assert (
            await staff.post(f"{ROOT}/campaigns/{first}/submit", json=submission)
        ).status_code == 202
        assert (
            await staff.post(f"{ROOT}/campaigns/{first}/submit", json=submission)
        ).status_code == 202
        assert (
            await staff.post(
                f"{ROOT}/campaigns/{branch_campaign}/submit", json=submission
            )
        ).status_code == 409
        revised = await staff.put(
            f"{ROOT}/campaigns/{first}",
            json=content(title_en="Rescheduled", scheduled_at=future),
        )
        assert revised.status_code == 200 and revised.json()["title"] == "Rescheduled"
        assert (await staff.post(f"{ROOT}/campaigns/{first}/cancel")).json()[
            "status"
        ] == "CANCELLED"
        assert (
            await staff.put(f"{ROOT}/campaigns/{first}", json=content())
        ).status_code == 409
        assert (await staff.get(f"{ROOT}/policy")).json()["remaining_today"] == 3
        page = (
            await platform.get(
                f"{support}/campaigns",
                params={"status": "CANCELLED", "search": "Resch", "page_size": 1},
            )
        ).json()
        assert page["total"] == 1 and page["items"][0]["id"] == first
        arabic_page = (
            await platform.get(
                f"{support}/campaigns",
                params={
                    "status": "CANCELLED",
                    "search": "رسالة",
                    "sort_by": "title",
                    "sort_language": "ar",
                },
            )
        ).json()
        assert arabic_page["total"] == 1 and arabic_page["items"][0]["id"] == first
        assert arabic_page["items"][0]["title_en"] == "Rescheduled"
        assert (
            await platform.patch(
                f"{support}/policy",
                json={"marketing_enabled": False, "marketing_daily_limit": 4},
            )
        ).json()["remaining_today"] == 4
        assert (
            await staff.post(
                f"{ROOT}/campaigns/{selection}/submit",
                json={"idempotency_key": str(uuid4())},
            )
        ).status_code == 409


async def test_worker_durable_quota_claims_and_guarded_results(
    browser, factory, make_tenant, make_user, login, redis, monkeypatch
):
    tenant = await make_tenant()
    merchant, branches = tenant
    owner = await make_user("quota-owner", tenant=tenant, role=RoleName.MERCHANT_OWNER)
    async with browser() as staff:
        await login(staff, owner.username)
        member = await customer(staff, branches[0].id, "+12025550151")
        async with factory.begin() as db:
            program = GoogleClass(
                merchant_id=merchant.id,
                class_id="12.class-" + "a" * 32,
                review_status="APPROVED",
            )
            db.add(program)
            await db.flush()
            db.add(
                GoogleObject(
                    merchant_id=merchant.id,
                    class_ref=program.id,
                    customer_id=UUID(member),
                    object_id="12.object-" + "a" * 32,
                    synced_tag=1,
                    has_users=True,
                )
            )
        campaigns = [await draft(staff) for _ in range(5)]
        for cid in campaigns:
            result = await staff.post(
                f"{ROOT}/campaigns/{cid}/submit", json={"idempotency_key": str(uuid4())}
            )
            assert result.status_code == 202, result.text

        async def start():
            async with factory.begin() as db:
                return await worker.start_due(db)

        before = perf_counter()
        for _ in range(5):
            assert all(
                isinstance(result, bool)
                for result in await asyncio.gather(
                    start(), start(), start(), return_exceptions=True
                )
            )
        print(
            f"Marketing concurrent quota: 5 campaigns, 3 worker contenders, {(perf_counter() - before) * 1000:.2f} ms"
        )
        async with factory() as db:
            rows = list(await db.scalars(select(Campaign)))
            started = {row.id for row in rows if row.status == CampaignStatus.SENDING}
            assert len(started) == 3
            assert sum(row.last_error == "DAILY_LIMIT_REACHED" for row in rows) == 2
        for cid in started:
            response = await staff.post(f"{ROOT}/campaigns/{cid}/cancel")
            assert response.status_code == 409
        stop = asyncio.Event()
        claim_recipients, complete_campaigns = (
            worker.claim_recipients,
            worker.complete_campaigns,
        )

        async def verify_claims(db, enabled):
            assert enabled
            claimed, changed = await claim_recipients(db, enabled)
            assert (
                not claimed and changed == 0
            )  # Unconsented recipients were skipped before claiming.
            return claimed, changed

        async def complete_and_stop(db):
            await complete_campaigns(db)
            stop.set()

        async def request(*args):
            pytest.fail("Live marketing authorization is required for every recipient.")

        monkeypatch.setattr(worker, "SessionLocal", factory)
        monkeypatch.setattr(worker, "claim_recipients", verify_claims)
        monkeypatch.setattr(worker, "complete_campaigns", complete_and_stop)
        await asyncio.wait_for(
            worker.run_campaigns(stop, SimpleNamespace(request=request), redis),
            timeout=5,
        )
        for cid in started:
            result = (await staff.get(f"{ROOT}/campaigns/{cid}")).json()
            assert result["status"] == "COMPLETED" and result["targeted_customers"] == 1
            assert result["google"]["skipped"] == 1
            assert result["apple"]["skipped"] == 0
            assert result["google"]["accepted"] == result["google"]["failed"] == 0
            detail = (await staff.get(f"{ROOT}/campaigns/{cid}/recipients")).json()[
                "items"
            ][0]
            assert detail["last_error"] == "MARKETING_AUTHORIZATION_REQUIRED"
            assert (
                detail["apple_status"] is None and detail["apple_skip_reason"] is None
            )
        assert (await staff.get(f"{ROOT}/policy")).json()["remaining_today"] == 0
        with pytest.raises(IntegrityError):
            async with factory.begin() as db:
                await db.execute(
                    text(
                        "UPDATE marketing_campaigns SET title='corrupted' WHERE status='COMPLETED'"
                    )
                )


@pytest.mark.parametrize("language", ["ar", "en"])
async def test_approved_synthetic_recipient_and_abandoned_attempt_reconcile(
    factory,
    make_tenant,
    make_user,
    redis,
    monkeypatch,
    language,
):
    from app.features.marketing import observations

    tenant = await make_tenant()
    merchant, branches = tenant
    owner = await make_user(
        "delivery-owner", tenant=tenant, role=RoleName.MERCHANT_OWNER
    )
    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setattr(settings, "GOOGLE_PROMOTIONAL_DELIVERY_ENABLED", True)
    monkeypatch.setattr(settings, "GOOGLE_WALLET_ISSUER_ID", "12")
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://pass.example.test")
    person = Customer(
        merchant_id=merchant.id,
        registration_branch_id=branches[0].id,
        full_name="Authorized Fixture",
        phone="+12025550155",
    )
    program = GoogleClass(
        merchant_id=merchant.id,
        class_id="12.class-" + "a" * 32,
        review_status="APPROVED",
    )
    async with factory.begin() as db:
        db.add_all([person, program])
        await db.flush()
        db.add(
            CustomerMarketingConsent(
                merchant_id=merchant.id,
                customer_id=person.id,
                granted=True,
                terms_version="promotional-v1",
                language=language,
            )
        )
        obj = GoogleObject(
            merchant_id=merchant.id,
            class_ref=program.id,
            customer_id=person.id,
            object_id="12.object-" + "b" * 32,
            synced_tag=1,
            has_users=False,
            issued_at=datetime.now(timezone.utc),
        )
        campaign = Campaign(
            merchant_id=merchant.id,
            created_by_user_id=owner.id,
            title="Offer",
            title_en="Offer",
            title_ar="عرض",
            message="Synthetic message",
            message_en="Synthetic message",
            message_ar="عرض <خاص>",
            link="https://pass.example.test/offer?a=1&b=2",
            target_type=TargetType.ALL_CUSTOMERS,
            status=CampaignStatus.SCHEDULED,
            execution_key=uuid4(),
        )
        db.add_all([obj, campaign])
    async with factory.begin() as db:
        assert await worker.start_due(db)
    async with factory.begin() as db:
        claims, count = await worker.claim_recipients(db, True)
        assert count == 1
        [before_send] = claims
        row = await db.get(
            CampaignRecipient, (before_send.campaign_id, before_send.customer_id)
        )
        row.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        consent = await db.get(CustomerMarketingConsent, (merchant.id, person.id))
        consent.language = "en" if language == "ar" else "ar"
    async with factory.begin() as db:
        claims, _ = await worker.claim_recipients(db, True)
    [original] = claims
    assert original.attempt_count == 2 and not original.reconcile_only
    remote = {
        "id": obj.object_id,
        "classId": program.class_id,
        "state": "ACTIVE",
        "hasUsers": True,
        "messages": [],
    }
    calls = []

    async def request(method, path, payload=None):
        calls.append((method, path))
        if method == "POST":
            remote["messages"].append(payload["message"])
            raise GoogleError("GOOGLE_TRANSPORT", retry_after=30)
        if len(calls) == 3:
            # The first reconciliation occurs while Google's object read is stale.
            return {**remote, "messages": []}
        return remote

    if language == "en":
        async with factory() as db:
            async with db.begin():
                candidates = await observations.review_targets(
                    db, merchant.id, select(Customer.id).where(Customer.id == person.id)
                )
            assert len(candidates) == 1
            assert await observations.refresh_saved(
                db, redis, SimpleNamespace(request=request), merchant.id, candidates
            )
            assert not await observations.refresh_saved(
                db, redis, SimpleNamespace(request=request), merchant.id, candidates
            )
            async with db.begin():
                assert (await db.get(GoogleObject, obj.id)).has_users is True
        assert [method for method, _ in calls] == ["GET"]
        calls.clear()
    else:
        async with factory() as db:
            async with db.begin():
                candidates = await observations.review_targets(
                    db, merchant.id, select(Customer.id).where(Customer.id == person.id)
                )
            [candidate] = candidates
            remote["hasUsers"] = False
            assert not await observations.refresh_saved(
                db, redis, SimpleNamespace(request=request), merchant.id, candidates
            )
            async with db.begin():
                checked = await db.get(GoogleObject, obj.id)
                assert (
                    checked.has_users is False
                    and checked.updated_at > candidate.updated_at
                )
            remote["hasUsers"] = True
        calls.clear()

    await worker.process(
        original, SimpleNamespace(request=request), redis, asyncio.Semaphore(1)
    )
    async with factory.begin() as db:
        row = (await db.scalars(select(CampaignRecipient))).one()
        assert (
            row.google_status == RecipientStatus.PROCESSING
            and row.last_error == "GOOGLE_RECONCILIATION_PENDING"
        )
        row.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    async with factory.begin() as db:
        reclaims, _ = await worker.claim_recipients(db, True)
    [reconcile] = reclaims
    assert reconcile.reconcile_only and reconcile.attempt_count == 2
    await worker._finish(original, Outcome(RecipientStatus.FAILED, "STALE_WORKER"))
    await worker.process(
        reconcile, SimpleNamespace(request=request), redis, asyncio.Semaphore(1)
    )
    async with factory.begin() as db:
        await worker.complete_campaigns(db)
        row = (await db.scalars(select(CampaignRecipient))).one()
        assert row.google_status == RecipientStatus.ACCEPTED and row.accepted_at
        assert (await db.get(Campaign, campaign.id)).status == CampaignStatus.COMPLETED
    assert [method for method, _ in calls] == ["GET", "POST", "GET", "GET"]
    assert remote["messages"][0]["messageType"] == "TEXT_AND_NOTIFY"
    [notification] = remote["messages"]
    label = "عرض التفاصيل" if language == "ar" else "View offer"
    assert (
        f'<a href="https://pass.example.test/offer?a=1&amp;b=2">{label}</a>'
        in notification["body"]
    )
    assert notification["header"] == ("عرض" if language == "ar" else "Offer")
    assert notification["body"].startswith(
        "عرض &lt;خاص&gt;" if language == "ar" else "Synthetic message"
    )
    assert "localizedHeader" not in notification and "localizedBody" not in notification

    # A removal between campaigns must clear the cached positive and never POST.
    remote["hasUsers"] = False
    calls.clear()
    async with factory.begin() as db:
        assert (await db.get(GoogleObject, obj.id)).has_users is True
        db.add(
            Campaign(
                merchant_id=merchant.id,
                created_by_user_id=owner.id,
                title="Second offer",
                message="Synthetic update",
                target_type=TargetType.ALL_CUSTOMERS,
                status=CampaignStatus.SCHEDULED,
                execution_key=uuid4(),
            )
        )
    async with factory.begin() as db:
        assert await worker.start_due(db)
    async with factory.begin() as db:
        [removed], _ = await worker.claim_recipients(db, True)
    await worker.process(
        removed, SimpleNamespace(request=request), redis, asyncio.Semaphore(1)
    )
    async with factory() as db:
        row = await db.get(CampaignRecipient, (removed.campaign_id, person.id))
        assert row.google_status == RecipientStatus.SKIPPED
        assert row.last_error == "GOOGLE_PASS_NOT_SAVED_OR_ACTIVE"
        assert (await db.get(GoogleObject, obj.id)).has_users is None
    assert [method for method, _ in calls] == ["GET"]


async def test_scheduled_campaign_checks_real_enrollment_consent_again_after_claim(
    browser,
    factory,
    make_tenant,
    make_user,
    login,
    redis,
    monkeypatch,
):
    tenant = await make_tenant("Consent campaign")
    merchant, branches = tenant
    owner = await make_user(
        "withdrawal-owner", tenant=tenant, role=RoleName.MERCHANT_OWNER
    )
    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setattr(settings, "GOOGLE_PROMOTIONAL_DELIVERY_ENABLED", True)
    enrollment = f"/api/v1/public/customers/enroll/{branches[0].registration_code}"
    async with browser() as staff, browser() as opted, browser() as declined:
        assert (await login(staff, owner.username)).status_code == 200
        for client, phone, consent in (
            (opted, "+12025550156", True),
            (declined, "+12025550157", False),
        ):
            assert (
                await client.post(
                    enrollment,
                    json={
                        "full_name": "Fixture Member",
                        "phone": phone,
                        "date_of_birth": "2000-02-29",
                        "promotional_consent": consent,
                    },
                )
            ).status_code == 202
        async with factory.begin() as db:
            people = (
                await db.scalars(
                    select(Customer)
                    .where(Customer.merchant_id == merchant.id)
                    .order_by(Customer.phone)
                )
            ).all()
            program = GoogleClass(
                merchant_id=merchant.id,
                class_id="12.class-" + "1" * 32,
                review_status="APPROVED",
            )
            db.add(program)
            await db.flush()
            for index, person in enumerate(people):
                db.add(
                    GoogleObject(
                        merchant_id=merchant.id,
                        class_ref=program.id,
                        customer_id=person.id,
                        object_id="12.object-" + str(index) * 32,
                        has_users=True,
                        synced_tag=1,
                    )
                )
        campaign_id = await draft(
            staff,
            target_type="SELECTED_CUSTOMERS",
            selected_customer_ids=[str(person.id) for person in people],
        )
        assert (
            await staff.post(
                f"{ROOT}/campaigns/{campaign_id}/submit",
                json={"idempotency_key": str(uuid4())},
            )
        ).status_code == 202
        async with factory.begin() as db:
            assert await worker.start_due(db)
        async with factory.begin() as db:
            [claim], changed = await worker.claim_recipients(db, True)
            assert changed == 1 and claim.customer_id == people[0].id
        assert (
            await opted.delete(
                "/api/v1/public/customers/wallet-session/promotional-consent"
            )
        ).status_code == 204

        async def forbidden_request(*args):
            pytest.fail("No provider request is allowed after consent withdrawal.")

        await worker.process(
            claim,
            SimpleNamespace(request=forbidden_request),
            redis,
            asyncio.Semaphore(1),
        )
        async with factory.begin() as db:
            await worker.complete_campaigns(db)
            recipients = (await db.scalars(select(CampaignRecipient))).all()
            assert len(recipients) == 2 and all(
                row.google_status == RecipientStatus.SKIPPED for row in recipients
            )
            assert {row.last_error for row in recipients} == {
                "MARKETING_AUTHORIZATION_REQUIRED"
            }
            assert (
                await db.get(Campaign, UUID(campaign_id))
            ).status == CampaignStatus.COMPLETED


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (
            GoogleError("GOOGLE_RATE_LIMIT", status=429, retry_after=20),
            Outcome(RecipientStatus.PENDING, "GOOGLE_RATE_LIMIT", 20),
        ),
        (
            GoogleError("GOOGLE_REJECTED", status=400),
            Outcome(RecipientStatus.FAILED, "GOOGLE_REJECTED"),
        ),
    ],
)
async def test_provider_rate_limit_and_permanent_rejection(
    error, expected, monkeypatch
):
    monkeypatch.setattr(settings, "GOOGLE_WALLET_ISSUER_ID", "12")
    class_id = "12.class-" + "a" * 32
    object_id = "12.object-" + "b" * 32
    calls = []

    async def request(method, path, payload=None):
        calls.append(method)
        if method == "POST":
            raise error
        return {
            "id": object_id,
            "classId": class_id,
            "state": "ACTIVE",
            "hasUsers": True,
        }

    async def approved():
        return True

    assert (
        await send_message(
            SimpleNamespace(request=request),
            class_id=class_id,
            object_id=object_id,
            campaign_id=uuid4(),
            title="Test",
            body="Test offer",
            link=None,
            allow_send=approved,
        )
        == expected
    )
    assert calls == ["GET", "POST"]


async def test_provider_checks_links_in_arabic_content(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_WALLET_ISSUER_ID", "12")
    class_id, object_id = "12.class-" + "a" * 32, "12.object-" + "b" * 32

    async def request(method, path, payload=None):
        assert method == "GET"
        return {
            "id": object_id,
            "classId": class_id,
            "state": "ACTIVE",
            "hasUsers": True,
        }

    async def approved():
        pytest.fail("The translated message must pass the link policy first.")

    outcome = await send_message(
        SimpleNamespace(request=request),
        class_id=class_id,
        object_id=object_id,
        campaign_id=uuid4(),
        title="Test",
        body="Offer",
        link=None,
        allow_send=approved,
        title_ar="عرض",
        body_ar="تفضل https://unrelated.example.test",
    )
    assert outcome == Outcome(RecipientStatus.SKIPPED, "GOOGLE_LINK_NOT_PASS_RELATED")


@pytest.mark.parametrize(
    ("remote", "error", "expected", "checks"),
    [
        ({"hasUsers": False}, None, "GOOGLE_PASS_NOT_SAVED_OR_ACTIVE", 0),
        ({"state": "INACTIVE"}, None, "GOOGLE_PASS_NOT_SAVED_OR_ACTIVE", 0),
        ({"classId": "different-class"}, None, "GOOGLE_RESOURCE_MISMATCH", 0),
        (
            {"messages": [{"id": f"prior-{index}"} for index in range(10)]},
            None,
            "GOOGLE_MESSAGE_CAPACITY",
            0,
        ),
        ({}, GoogleError("GOOGLE_NOT_FOUND", status=404), "GOOGLE_OBJECT_MISSING", 0),
        ({}, None, "GOOGLE_MARKETING_INELIGIBLE", 1),
    ],
)
async def test_translated_payload_keeps_delivery_gates(
    monkeypatch, remote, error, expected, checks
):
    monkeypatch.setattr(settings, "GOOGLE_WALLET_ISSUER_ID", "12")
    class_id, object_id = "12.class-" + "a" * 32, "12.object-" + "b" * 32
    requests, authorizations = [], []

    async def request(method, path, payload=None):
        requests.append(method)
        if error is not None:
            raise error
        return {
            "id": object_id,
            "classId": class_id,
            "state": "ACTIVE",
            "hasUsers": True,
            **remote,
        }

    async def approved():
        authorizations.append(True)
        return False

    outcome = await send_message(
        SimpleNamespace(request=request),
        class_id=class_id,
        object_id=object_id,
        campaign_id=uuid4(),
        title="Test",
        body="Offer",
        title_ar="عرض",
        body_ar="عرض خاص",
        link=None,
        allow_send=approved,
    )
    assert outcome.reason == expected
    assert requests == ["GET"] and len(authorizations) == checks


@pytest.mark.parametrize(
    ("observed", "exists", "status", "reason"),
    [
        (True, True, RecipientStatus.ACCEPTED, None),
        (True, False, RecipientStatus.FAILED, "GOOGLE_OUTCOME_UNKNOWN"),
        (False, False, RecipientStatus.FAILED, "GOOGLE_OUTCOME_UNKNOWN"),
    ],
)
async def test_translated_campaign_reconciliation_is_read_only(
    monkeypatch, observed, exists, status, reason
):
    monkeypatch.setattr(settings, "GOOGLE_WALLET_ISSUER_ID", "12")
    class_id, object_id = "12.class-" + "a" * 32, "12.object-" + "b" * 32
    campaign = uuid4()
    requests = []

    async def request(method, path, payload=None):
        requests.append(method)
        if not observed:
            raise GoogleError("GOOGLE_TRANSPORT")
        return {
            "id": object_id,
            "classId": class_id,
            "messages": [{"id": f"campaign-{campaign.hex}"}] if exists else [],
        }

    async def approved():
        pytest.fail("Reconciliation can only observe the provider's earlier outcome.")

    outcome = await send_message(
        SimpleNamespace(request=request),
        class_id=class_id,
        object_id=object_id,
        campaign_id=campaign,
        title="Test",
        body="Offer",
        link=None,
        allow_send=approved,
        title_ar="عرض",
        body_ar="رسالة",
        reconcile_only=True,
    )
    assert requests == ["GET"]
    assert outcome == Outcome(status, reason)


async def test_large_preview_materialization_and_due_plan(
    factory, make_tenant, make_user
):
    tenant = await make_tenant()
    merchant, branches = tenant
    owner = await make_user("perf-owner", tenant=tenant, role=RoleName.MERCHANT_OWNER)
    campaign = Campaign(
        merchant_id=merchant.id,
        created_by_user_id=owner.id,
        title="Fixture",
        message="Fixture",
        target_type=TargetType.BY_BRANCH,
        target_branch_id=branches[0].id,
        status=CampaignStatus.SCHEDULED,
        execution_key=uuid4(),
    )
    async with factory.begin() as db:
        db.add(campaign)
        await db.execute(
            text("""
            INSERT INTO customers (id, merchant_id, registration_branch_id, full_name, phone)
            SELECT gen_random_uuid(), :merchant, :branch, 'Performance', '+1202555' || lpad(n::text,4,'0')
            FROM generate_series(1, 1500) n
        """),
            {"merchant": merchant.id, "branch": branches[0].id},
        )
        await db.execute(
            text("""
            INSERT INTO customer_marketing_consent (merchant_id, customer_id, granted, terms_version, language)
            SELECT merchant_id, id, true, 'promotional-v1', 'en' FROM customers WHERE merchant_id = :merchant
        """),
            {"merchant": merchant.id},
        )
    engine = factory.kw["bind"].sync_engine
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        before = perf_counter()
        async with factory.begin() as db:
            estimate = await service.preview(db, campaign, merchant)
        elapsed = (perf_counter() - before) * 1000
        assert estimate.targeted_customers == 1500 and len(statements) == 1
        print(
            f"Marketing audience preview: 1500 customers, {len(statements)} statement, {elapsed:.2f} ms"
        )
        statements.clear()
        before = perf_counter()
        async with factory.begin() as db:
            loaded = await db.get(Campaign, campaign.id)
            await service.materialize(db, loaded, datetime.now(timezone.utc))
        elapsed = (perf_counter() - before) * 1000
        print(
            f"Marketing recipient materialization: 1500 customers, {len(statements)} statements, {elapsed:.2f} ms"
        )
        assert len(statements) == 2
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    async with factory.begin() as db:
        assert (
            await db.scalar(select(func.count()).select_from(CampaignRecipient)) == 1500
        )
        plan = (
            (
                await db.execute(
                    text("""
            EXPLAIN (ANALYZE, COSTS OFF, TIMING OFF)
            SELECT id FROM marketing_campaigns WHERE status = 'SCHEDULED'
            AND coalesce(scheduled_at, updated_at) <= statement_timestamp()
            ORDER BY coalesce(scheduled_at, updated_at), id LIMIT 1
        """)
                )
            )
            .scalars()
            .all()
        )
        print("Marketing due plan\n" + "\n".join(plan))
        loaded = await db.get(Campaign, campaign.id)
        loaded.status = CampaignStatus.SENDING
        loaded.started_at = datetime.now(timezone.utc)
        await db.execute(
            text("""
            INSERT INTO marketing_campaigns (id, merchant_id, created_by_user_id, title, message, target_type)
            SELECT gen_random_uuid(), :merchant, :owner, 'History ' || n, 'Fixture', 'ALL_CUSTOMERS'
            FROM generate_series(1, 250) n
        """),
            {"merchant": merchant.id, "owner": owner.id},
        )
    event.listen(engine, "before_cursor_execute", capture)
    try:
        statements.clear()
        before = perf_counter()
        async with factory.begin() as db:
            page = await service.history(
                db, merchant.id, CampaignFilters(page=2, page_size=25)
            )
        assert len(page.items) == 25 and len(statements) == 3
        print(
            f"Marketing history: 251 campaigns, page of 25, 3 statements, {(perf_counter() - before) * 1000:.2f} ms"
        )
        statements.clear()
        before = perf_counter()
        async with factory.begin() as db:
            claims, changed = await worker.claim_recipients(db, False)
        assert not claims and changed == 8 and len(statements) == 1
        print(
            f"Marketing recipient claim: 8 of 1500 rows, 1 statement, {(perf_counter() - before) * 1000:.2f} ms"
        )
    finally:
        event.remove(engine, "before_cursor_execute", capture)


async def test_recurring_birthday_audience_uses_actual_calendar_and_tenant_scope(
    factory, make_tenant
):
    merchant, branches = await make_tenant()
    foreign, outside = await make_tenant()
    profiles = [
        (merchant, branches[0], "Year end", date(2000, 12, 31)),
        (merchant, branches[0], "New year", date(2001, 1, 1)),
        (merchant, branches[0], "Leap birthday", date(2004, 2, 29)),
        (merchant, branches[0], "No birthday", None),
        (merchant, branches[1], "Other branch", date(2001, 1, 1)),
        (foreign, outside[0], "Other tenant", date(2001, 1, 1)),
    ]
    async with factory.begin() as db:
        for i, (tenant, branch, name, birthday) in enumerate(profiles):
            db.add(
                Customer(
                    merchant_id=tenant.id,
                    registration_branch_id=branch.id,
                    full_name=name,
                    date_of_birth=birthday,
                    phone=f"+1202555018{i}",
                )
            )

    async def targeted(instant, window, days=None):
        from app.features.marketing.schema import AudienceInput

        filters = AudienceFilters(
            branch_ids=[branches[0].id], birthday=window, upcoming_days=days
        )
        query = service.audience(
            merchant.id,
            AudienceInput(
                target_type=TargetType.ALL_CUSTOMERS, audience_filters=filters
            ),
            instant,
        )
        async with factory() as db:
            return set(await db.scalars(query.with_only_columns(Customer.full_name)))

    assert await targeted(
        datetime(2026, 12, 31, 20, 30, tzinfo=timezone.utc), "UPCOMING", 2
    ) == {"Year end", "New year"}
    assert await targeted(
        datetime(2026, 12, 31, 22, 30, tzinfo=timezone.utc), "TODAY"
    ) == {"New year"}
    assert (
        await targeted(datetime(2027, 2, 1, tzinfo=BUSINESS_ZONE), "THIS_MONTH")
        == set()
    )
    assert await targeted(datetime(2028, 2, 1, tzinfo=BUSINESS_ZONE), "THIS_MONTH") == {
        "Leap birthday"
    }


async def test_marketing_preview_history_and_analytics_respect_selected_branch(
    browser, factory, make_tenant, make_user, login
):
    tenant = await make_tenant("Audience scope")
    merchant, branches = tenant
    _, outside = await make_tenant("Unrelated audience")
    owner = await make_user(
        "birthday-owner", tenant=tenant, role=RoleName.MERCHANT_OWNER
    )
    employee = await make_user("birthday-clerk", tenant=tenant)
    today = datetime.now(BUSINESS_ZONE).date()
    async with browser() as staff, browser() as worker_client:
        await login(staff, owner.username)
        await login(worker_client, employee.username)
        for branch, phone in zip(
            branches, ("+12025550151", "+12025550152"), strict=True
        ):
            result = await staff.post(
                "/api/v1/my/customers",
                json={
                    "full_name": "Synthetic birthday",
                    "phone": phone,
                    "date_of_birth": today.replace(year=2004).isoformat(),
                    "registration_branch_id": str(branch.id),
                },
            )
            assert result.status_code == 201, result.text
        payload = {
            "target_type": "ALL_CUSTOMERS",
            "audience_filters": {
                "birthday": "TODAY",
                "branch_ids": [str(branches[0].id)] * 2,
            },
        }
        endpoint = f"{ROOT}/audience/preview"
        preview = await staff.post(endpoint, json=payload)
        assert (
            preview.status_code == 200 and preview.json()["targeted_customers"] == 1
        ), preview.text
        assert "date_of_birth" not in preview.text and "+1202" not in preview.text
        assert (await worker_client.post(endpoint, json=payload)).status_code == 403
        assert (
            await staff.post(
                endpoint,
                json={
                    **payload,
                    "audience_filters": {"branch_ids": [str(outside[0].id)]},
                },
            )
        ).status_code == 404
        campaign_id = await draft(staff, name="Birthday fixture", **payload)
        campaigns = await staff.get(
            f"{ROOT}/campaigns",
            params={"branch_id": str(branches[0].id), "search": "Birthday"},
        )
        assert campaigns.status_code == 200 and campaigns.json()["total"] == 1, (
            campaigns.text
        )
        labels = campaigns.json()["items"][0]["target_branches"]
        assert list(labels) == [str(branches[0].id)]
        assert labels[str(branches[0].id)]["name"] == branches[0].name
        outside_period = await staff.get(
            f"{ROOT}/campaigns",
            params={"date_from": "2000-01-01", "date_to": "2000-01-02"},
        )
        assert outside_period.status_code == 200 and outside_period.json()["total"] == 0
        wrong_branch = await staff.get(
            f"{ROOT}/campaigns", params={"branch_id": str(branches[1].id)}
        )
        assert wrong_branch.status_code == 200 and wrong_branch.json()["total"] == 0
        assert (
            await staff.post(
                f"{ROOT}/campaigns/{campaign_id}/submit",
                json={"idempotency_key": str(uuid4())},
            )
        ).status_code == 202
        async with factory.begin() as db:
            assert await worker.start_due(db)
        notifications = await staff.get(
            f"{ROOT}/notifications", params={"branch_id": str(branches[0].id)}
        )
        assert (
            notifications.status_code == 200 and notifications.json()["total"] == 1
        ), notifications.text
        assert notifications.json()["items"][0]["status"] == "SKIPPED"
        events = await staff.get(f"{ROOT}/campaigns/{campaign_id}/events")
        assert events.status_code == 200 and "marketing.campaign_started" in events.text
        analytics = await staff.get(
            "/api/v1/analytics/merchant/marketing",
            params={
                "branch_id": str(branches[0].id),
                "include_breakdown": True,
                "preset": "TODAY",
            },
        )
        assert analytics.status_code == 200, analytics.text
        assert analytics.json()["distinct_targeted_customers"] == 1
        assert analytics.json()["campaigns"][0]["name"] == "Birthday fixture"


@pytest.mark.parametrize("proximity", [True, False])
async def test_automatic_birthday_is_durable_consent_scoped_and_deduplicated(
    browser, factory, make_tenant, make_user, login, monkeypatch, proximity
):
    from app.features.marketing import birthday

    tenant = await make_tenant("Birthday Club")
    merchant, branches = tenant
    owner = await make_user(
        "birthday-owner", tenant=tenant, role=RoleName.MERCHANT_OWNER
    )
    employee = await make_user("birthday-clerk", tenant=tenant)
    due = datetime.now(BUSINESS_ZONE).date() + timedelta(days=1)
    path = f"{ROOT}/birthday"
    draft = {
        "delivery_provider": "BOTH",
        "enabled": True,
        "days_before": 1,
        "local_time": "00:00",
        "title_ar": "هدية عيد الميلاد",
        "title_en": "A birthday gift",
        "message_ar": "عيد ميلاد سعيد",
        "message_en": "Happy birthday from the club",
    }
    async with browser() as staff, browser() as clerk:
        assert (await login(staff, owner.username)).is_success
        assert (await login(clerk, employee.username)).is_success
        assert (await clerk.put(path, json=draft)).status_code == 403
        assert (await staff.get(path)).json() is None
        assert (
            await staff.put(path, json={**draft, "local_time": "00:00Z"})
        ).status_code == 422
        consented = UUID(await customer(staff, branches[0].id, "+12025550171"))
        without_consent = UUID(await customer(staff, branches[0].id, "+12025550172"))
        async with factory.begin() as db:
            for customer_id in (consented, without_consent):
                record = await db.get(Customer, customer_id)
                record.date_of_birth = date(2000, due.month, due.day)
                if customer_id == consented:
                    record.proximity_notifications_enabled = proximity
            db.add(
                CustomerMarketingConsent(
                    merchant_id=merchant.id,
                    customer_id=consented,
                    granted=True,
                    terms_version="promotional-v1",
                    language="ar",
                )
            )
        saved = await staff.put(path, json=draft)
        assert saved.is_success
        assert saved.json()["last_execution"] is None
        initial_run = datetime.fromisoformat(saved.json()["next_run_at"])
        assert initial_run.astimezone(BUSINESS_ZONE).strftime("%H:%M") == "00:00"
        assert (await staff.get(path)).json()["days_before"] == 1
        monkeypatch.setattr(settings, "GOOGLE_WALLET_ENABLED", True)
        monkeypatch.setattr(settings, "GOOGLE_PROMOTIONAL_DELIVERY_ENABLED", True)

        async def enqueue():
            async with factory.begin() as db:
                return await birthday.enqueue_due(db)

        assert sum(await asyncio.gather(enqueue(), enqueue())) == 1
        async with factory() as db:
            greeting = (
                await db.scalars(
                    select(Campaign).where(Campaign.birthday_occurrence == due)
                )
            ).one()
            recipient = (
                await db.scalars(
                    select(CampaignRecipient).where(
                        CampaignRecipient.campaign_id == greeting.id
                    )
                )
            ).one()
            assert recipient.customer_id == consented
            assert recipient.birthday_occurrence == due
            assert greeting.title == draft["title_en"]
            assert greeting.title_ar == draft["title_ar"]
            assert greeting.delivery_provider == "BOTH"
        schedule = (await staff.get(path)).json()
        next_run = datetime.fromisoformat(schedule["next_run_at"])
        assert next_run.astimezone(BUSINESS_ZONE).date() == due
        assert schedule["last_execution"]["id"] == str(greeting.id)
        assert (
            await staff.put(
                path, json={**draft, "message_en": "Updated for future birthdays"}
            )
        ).is_success
        assert await enqueue()
        async with factory.begin() as db:
            assert await db.scalar(select(func.count()).select_from(Campaign)) == 1
            async with db.begin_nested() as savepoint:
                assert await worker.start_due(db)
                snapshot = await db.scalar(
                    select(CampaignRecipient.notification_language).where(
                        CampaignRecipient.campaign_id == greeting.id
                    )
                )
                assert snapshot == "ar"
                await savepoint.rollback()
        paused = await staff.put(path, json={**draft, "enabled": False})
        assert paused.is_success and paused.json()["next_run_at"] is None
        async with factory.begin() as db:
            assert await worker.start_due(db)
            result = await db.get(Campaign, greeting.id)
            assert result.status == CampaignStatus.FAILED
            assert result.last_error == "BIRTHDAY_AUTOMATION_DISABLED"


@pytest.mark.parametrize("proximity", [True, False])
async def test_reward_alert_consolidates_new_eligibility_in_the_earning_branch(
    browser, factory, make_tenant, make_user, login, monkeypatch, proximity
):
    monkeypatch.setattr(settings, "GOOGLE_WALLET_ENABLED", True)
    monkeypatch.setattr(settings, "GOOGLE_PROMOTIONAL_DELIVERY_ENABLED", True)
    tenant = await make_tenant()
    merchant, (east, west) = tenant
    owner = await make_user(
        "reward-alert-owner", tenant=tenant, role=RoleName.MERCHANT_OWNER
    )
    async with browser() as staff:
        assert (await login(staff, owner.username)).is_success
        target = await customer(staff, east.id, "+12025550143")
        assert (
            await staff.put(f"{ROOT}/reward-alerts", json={"enabled": True})
        ).status_code == 200
        async with factory.begin() as db:
            program = await db.get(LoyaltySettings, merchant.id)
            member = await db.get(Customer, UUID(target))
            member.proximity_notifications_enabled = proximity
            program.earning_mode = EarningMode.VISIT_BASED
            program.points_per_rule = 3
            program.allow_cross_branch_redemption = False
            db.add(
                CustomerMarketingConsent(
                    merchant_id=merchant.id,
                    customer_id=UUID(target),
                    granted=True,
                    terms_version="promotional-v1",
                    language="en",
                )
            )
            db.add(
                Reward(
                    merchant_id=merchant.id,
                    name="Voucher",
                    points_required=100,
                    reward_type=RewardType.VOUCHER,
                    reward_value=Decimal("25"),
                    currency="ILS",
                )
            )

        async def earn(branch):
            request = {"customer_id": target, "branch_id": str(branch.id)}
            preview = await staff.post("/api/v1/my/loyalty/earn/preview", json=request)
            assert preview.status_code == 200, preview.text
            result = preview.json()
            movement = await staff.post(
                "/api/v1/my/loyalty/transactions",
                json={
                    **request,
                    "settings_version": result["settings_version"],
                    "expected_balance_before": str(result["balance_before"]),
                    "idempotency_key": str(uuid4()),
                },
            )
            assert movement.status_code == 201, movement.text
            return movement.json()

        await earn(east)
        await earn(west)
        async with factory() as db:
            assert not (await db.scalars(select(Campaign))).all()
        crossing = await earn(east)
        await earn(east)
        async with factory() as db:
            [alert] = (await db.scalars(select(Campaign))).all()
            assert str(alert.reward_origin_id) == crossing["id"]
            assert (alert.reward_floor, alert.reward_ceiling) == (3, 6)
            [recipient] = (await db.scalars(select(CampaignRecipient))).all()
            assert str(recipient.customer_id) == target

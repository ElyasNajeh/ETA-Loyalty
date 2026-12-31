import asyncio
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text

from app.core.business_time import BUSINESS_ZONE
from app.core.config import settings
from app.features.authorization.registry import RoleName
from app.features.branches.model import Branch
from app.features.customers.model import Customer, CustomerMarketingConsent
from app.features.marketing import reactivation, recurring, worker
from app.features.marketing.model import (
    BirthdaySchedule,
    Campaign,
    CampaignRecipient,
    DeliveryProvider,
    ReactivationSchedule,
    RecipientStatus,
)
from app.features.marketing.provider import Outcome
from app.features.merchants.model import Merchant
from app.features.wallet.model import (
    GoogleClass,
    GoogleObject,
    WalletDevice,
    WalletPass,
    WalletRegistration,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
PATH = "/api/v1/my/marketing/reactivation"


async def visit(
    db, member, branch, owner_id, when, *, amount=50, mode="QUANTITY_BASED"
):
    key = uuid4()
    await db.execute(
        text("""
        INSERT INTO loyalty_transactions (id,merchant_id,branch_id,customer_id,actor_user_id,
            transaction_type,program_type,purchase_amount,currency,points_delta,balance_before,
            balance_after,settings_snapshot,idempotency_key,request_hash,created_at)
        VALUES (:id,:merchant,:branch,:member,:owner,
            'EARN','STAMPS',:amount,'ILS',0,0,0,jsonb_build_object('earning_mode',CAST(:mode AS text)),
            :id,repeat('a',64),:when)
    """),
        dict(
            id=key,
            merchant=member.merchant_id,
            branch=branch,
            member=member.id,
            owner=owner_id,
            amount=amount,
            mode=mode,
            when=when,
        ),
    )
    await db.execute(
        text(
            "INSERT INTO loyalty_transaction_allocations VALUES (:merchant,:id,:branch,0)"
        ),
        dict(merchant=member.merchant_id, id=key, branch=branch),
    )
    return key


@pytest.mark.parametrize("proximity", [True, False])
async def test_reactivation_calendar_cycles_and_provider_independence(
    browser, factory, make_tenant, make_user, login, monkeypatch, proximity
):
    monkeypatch.setattr(worker, "SessionLocal", factory)
    for flag in (
        "GOOGLE_WALLET_ENABLED",
        "GOOGLE_PROMOTIONAL_DELIVERY_ENABLED",
        "APPLE_WALLET_ENABLED",
        "APPLE_APNS_ENABLED",
        "APPLE_PROMOTIONAL_DELIVERY_ENABLED",
    ):
        monkeypatch.setattr(settings, flag, True)
    tenant = await make_tenant("Cycle fixture")
    merchant, branches = tenant
    foreign, outside = await make_tenant("Other merchant")
    owner = await make_user("return-owner", tenant=tenant, role=RoleName.MERCHANT_OWNER)
    employee = await make_user("return-clerk", tenant=tenant)
    now = datetime.now(BUSINESS_ZONE)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    days_old = midnight - timedelta(days=20)
    visits = {}
    async with factory.begin() as db:
        branch = await db.get(Branch, branches[1].id)
        branch.is_active = False
        program = GoogleClass(
            merchant_id=merchant.id,
            class_id=f"12.class-{uuid4().hex}",
            review_status="APPROVED",
        )
        db.add(program)
        await db.flush()
        for offset, (age, name) in enumerate(
            (
                (19, "Wait"),
                (20, "Exact"),
                (40, "Late"),
                (40, "Return"),
                (30, "No consent"),
                (30, "No card"),
                (30, "Disabled"),
                (40, "Manual"),
                (40, "Other tenant"),
            )
        ):
            scope, registration = (
                (foreign, outside[0])
                if name == "Other tenant"
                else (merchant, branches[1 if name == "Disabled" else 0])
            )
            person = Customer(
                merchant_id=scope.id,
                registration_branch_id=registration.id,
                full_name=name,
                proximity_notifications_enabled=proximity,
                phone=f"+1202555018{offset}",
                created_at=midnight - timedelta(days=age),
            )
            db.add(person)
            await db.flush()
            visits[name] = person
            if name != "No consent":
                db.add(
                    CustomerMarketingConsent(
                        customer_id=person.id,
                        merchant_id=scope.id,
                        granted=True,
                        terms_version="promotional-v1",
                        language="ar",
                    )
                )
            if name not in ("No card", "Other tenant"):
                db.add(
                    GoogleObject(
                        merchant_id=merchant.id,
                        class_ref=program.id,
                        customer_id=person.id,
                        object_id=f"12.object-{uuid4().hex}",
                        synced_tag=1,
                    )
                )
        apple = WalletPass(
            merchant_id=merchant.id,
            customer_id=visits["Exact"].id,
            serial_number=uuid4().hex,
            authentication_token="fixture",
        )
        device = WalletDevice(device_library_identifier="fixture", push_token="12")
        db.add_all((apple, device))
        await db.flush()
        db.add(WalletRegistration(pass_id=apple.id, device_id=device.id))
        cycle = await visit(
            db,
            visits["Exact"],
            branches[0].id,
            owner.id,
            days_old + timedelta(hours=23),
        )
        await visit(
            db,
            visits["Manual"],
            branches[0].id,
            owner.id,
            now,
            amount=None,
            mode="MANUAL",
        )

    async def due():
        async with factory.begin() as db:
            return await reactivation.enqueue_due(db)

    async def rewind():
        async with factory.begin() as db:
            schedule = await db.get(ReactivationSchedule, merchant.id)
            schedule.next_run_at = midnight

    async with browser() as staff, browser() as clerk:
        await login(staff, owner.username)
        await login(clerk, employee.username)
        assert (await staff.get(PATH)).json() is None
        assert (await clerk.get(PATH)).status_code == 403
        values = {
            "delivery_provider": "BOTH",
            "local_time": "00:00",
            "message_ar": "مرحبًا",
            "message_en": "Come back soon",
        }
        paused = await staff.put(PATH, json=values)
        assert paused.status_code == 200, paused.text
        assert (
            paused.json()["inactivity_days"] == 20
            and paused.json()["next_run_at"] is None
        )
        await rewind()
        assert not await due()
        for invalid in (
            {"inactivity_days": 0},
            {"local_time": "09:00Z"},
            {"message_ar": " "},
        ):
            assert (
                await staff.put(PATH, json={**values, **invalid})
            ).status_code == 422
        saved = await staff.put(PATH, json={**values, "enabled": True})
        assert saved.is_success
        assert (
            datetime.fromisoformat(saved.json()["next_run_at"])
            .astimezone(BUSINESS_ZONE)
            .strftime("%H:%M")
            == "00:00"
        )
        async with factory() as db:
            configured = await db.get(ReactivationSchedule, merchant.id)
            configured.delivery_provider = DeliveryProvider.APPLE
            assert set(await db.scalars(reactivation._audience(configured, now))) == {
                visits["Exact"].id
            }
            configured.delivery_provider = DeliveryProvider.GOOGLE
            assert set(await db.scalars(reactivation._audience(configured, now))) == {
                visits[name].id for name in ("Exact", "Late", "Return", "Manual")
            }
        await rewind()
        assert sum(await asyncio.gather(due(), due())) == 1
        async with factory.begin() as db:
            campaign = (await db.scalars(select(Campaign))).one()
            assert campaign.reactivation
            recipients = {
                row.customer_id: row
                for row in await db.scalars(select(CampaignRecipient))
            }
            assert set(recipients) == {
                visits[name].id for name in ("Exact", "Late", "Return", "Manual")
            }
            assert recipients[visits["Exact"].id].reactivation_cycle == cycle
            assert recipients[visits["Late"].id].reactivation_cycle == visits["Late"].id
            assert await worker.start_due(db)
        async with factory.begin() as db:
            return_cycle = await visit(
                db, visits["Return"], branches[0].id, owner.id, now
            )
            # Viewing and refreshing a pass update its own records, never the visit ledger.
            await db.execute(
                select(func.wallet_queue_updates(merchant.id, visits["Exact"].id, True))
            )
        async with factory.begin() as db:
            claims, _ = await worker.claim_recipients(db, True)
            assert {item.customer_id for item in claims} == {
                visits[name].id for name in ("Exact", "Late", "Manual")
            }
            assert await worker.stage_apple_updates(db)
            rows = {
                row.customer_id: row
                for row in await db.scalars(select(CampaignRecipient))
            }
            assert rows[visits["Return"].id].last_error == "REACTIVATION_INELIGIBLE"
            assert (
                rows[visits["Return"].id].apple_skip_reason == "REACTIVATION_INELIGIBLE"
            )
            assert rows[visits["Exact"].id].apple_status == RecipientStatus.PROCESSING
        async with factory.begin() as db:
            assert not (await worker.claim_recipients(db, True))[0]
        for item in claims:
            if item.customer_id == visits["Exact"].id:
                await worker._finish(
                    item, Outcome(RecipientStatus.PENDING, "GOOGLE_TEMPORARY", 1)
                )
            else:
                await worker._finish(item, Outcome(RecipientStatus.ACCEPTED))
        async with factory.begin() as db:
            exact = await db.get(CampaignRecipient, (campaign.id, visits["Exact"].id))
            assert exact.apple_status == RecipientStatus.PROCESSING
            assert exact.google_status == RecipientStatus.PENDING
            exact.next_attempt_at = now
            await db.flush()
            retrying, _ = await worker.claim_recipients(db, True)
            assert len(retrying) == 1 and retrying[0].attempt_count == 2
        await worker._finish(retrying[0], Outcome(RecipientStatus.ACCEPTED))
        async with factory.begin() as db:
            exact = await db.get(CampaignRecipient, (campaign.id, visits["Exact"].id))
            exact.apple_status = RecipientStatus.FAILED
            exact.apple_skip_reason = "APPLE_FIXTURE_TIMEOUT"
            await worker.complete_campaigns(db)
        result = (await staff.get(PATH)).json()
        assert result["last_execution"]["source"] == "REACTIVATION"
        assert result["last_execution"]["google"]["accepted"] == 3
        assert result["last_execution"]["apple"]["failed"] == 1
        assert (await staff.put(PATH, json={**values, "enabled": False})).is_success
        assert (
            await staff.put(
                PATH,
                json={
                    **values,
                    "enabled": True,
                    "inactivity_days": 21,
                    "title_en": "Edited",
                    "delivery_provider": "GOOGLE",
                },
            )
        ).is_success
        await rewind()
        assert await due()
        async with factory() as db:
            assert await db.scalar(select(func.count()).select_from(Campaign)) == 1
            schedule = await db.get(ReactivationSchedule, merchant.id)
            future = await db.execute(
                reactivation._audience(schedule, now + timedelta(days=21))
            )
            matched = set(future.tuples().all())
            assert (visits["Return"].id, return_cycle) in matched
            assert not {
                visits[name].id for name in ("Exact", "Late", "Manual")
            }.intersection(customer_id for customer_id, _ in matched)

        history = (await staff.get("/api/v1/my/marketing/campaigns")).json()
        assert history["items"][0]["source"] == "REACTIVATION"

        # A previous cycle became the oldest eligible visit again. Even if it
        # repeatedly skips (such as an unsaved object), a new candidate gets a turn.
        monkeypatch.setattr(reactivation, "BATCH_SIZE", 1)
        async with factory.begin() as db:
            await visit(
                db, visits["Late"], branches[0].id, owner.id, now - timedelta(days=25)
            )
            released = Campaign(
                merchant_id=merchant.id,
                created_by_user_id=owner.id,
                title="Earlier reactivation",
                message="Earlier message",
                target_type=campaign.target_type,
                reactivation=True,
            )
            db.add(released)
            await db.flush()
            db.add(
                CampaignRecipient(
                    merchant_id=merchant.id,
                    campaign_id=released.id,
                    customer_id=visits["Late"].id,
                    google_status=RecipientStatus.SKIPPED,
                    last_error="GOOGLE_PASS_NOT_SAVED_OR_ACTIVE",
                )
            )
            await db.flush()
            schedule = await db.get(ReactivationSchedule, merchant.id)
            first = await db.scalar(
                reactivation._audience(schedule, now + timedelta(days=3))
            )
            assert first == visits["Wait"].id


@pytest.mark.parametrize("schedule_type", [BirthdaySchedule, ReactivationSchedule])
async def test_due_scheduler_advances_other_merchants_while_oldest_is_locked(
    factory, make_tenant, make_user, monkeypatch, schedule_type
):
    from datetime import time

    monkeypatch.setattr(recurring.service, "google_blocker", lambda: None)
    first, second = await make_tenant(), await make_tenant()
    now = datetime.now(BUSINESS_ZONE)
    specific = {"days_before": 0} if schedule_type is BirthdaySchedule else {}
    async with factory.begin() as db:
        for index, tenant in enumerate((first, second)):
            owner = await make_user(
                f"due-owner-{index}", tenant=tenant, role=RoleName.MERCHANT_OWNER
            )
            db.add(
                schedule_type(
                    merchant_id=tenant[0].id,
                    owner_id=owner.id,
                    enabled=True,
                    local_time=time(0),
                    next_run_at=now - timedelta(days=2 - index),
                    delivery_provider=DeliveryProvider.GOOGLE,
                    message_en="Come back soon",
                    message_ar="أهلًا وسهلًا",
                    **specific,
                )
            )

    async with factory.begin() as locked:
        await locked.scalar(
            select(Merchant.id).where(Merchant.id == first[0].id).with_for_update()
        )
        async with factory.begin() as other:
            claimed, _, advanced = await asyncio.wait_for(
                recurring.claim_due(other, schedule_type), 3
            )
            assert (
                advanced and claimed is not None and claimed.merchant_id == second[0].id
            )
    async with factory.begin() as db:
        claimed, _, advanced = await recurring.claim_due(db, schedule_type)
        assert advanced and claimed is not None and claimed.merchant_id == first[0].id

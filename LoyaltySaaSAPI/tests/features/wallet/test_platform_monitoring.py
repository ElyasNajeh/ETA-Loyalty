import asyncio
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.features.authorization.registry import RoleName
from app.features.customers.model import Customer
from app.features.marketing.model import (
    Campaign,
    CampaignRecipient,
    CampaignStatus,
    RecipientStatus,
    TargetType,
)
from app.features.wallet.health import heartbeat_key
from app.features.wallet.model import GoogleClass, GoogleObject, JobStatus, WalletJob

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
WALLET = "/api/v1/admin/wallet"
MARKETING = "/api/v1/admin/marketing"


async def test_platform_wallet_reports_observations_and_deduplicates_safe_retry(
    browser, factory, redis, make_tenant, make_user, login, monkeypatch
):
    tenant = await make_tenant("Monitoring Store")
    merchant, branches = tenant
    other, _ = await make_tenant("Unrelated store")
    admin = await make_user("monitor-platform", role=RoleName.SUPER_ADMIN)
    owner = await make_user(
        "monitor-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    async with factory.begin() as db:
        customer = Customer(
            merchant_id=merchant.id,
            registration_branch_id=branches[0].id,
            full_name="Private fixture name",
            phone="+12025550140",
        )
        db.add(customer)
        program = GoogleClass(
            merchant_id=merchant.id,
            class_id=f"12.class-{uuid4().hex}",
            review_status="APPROVED",
        )
        db.add(program)
        await db.flush()
        item = GoogleObject(
            merchant_id=merchant.id,
            class_ref=program.id,
            customer_id=customer.id,
            object_id=f"12.object-{uuid4().hex}",
            has_users=False,
        )
        db.add(item)
        await db.flush()
        item.issued_at = datetime.now(timezone.utc)
        db.add(
            WalletJob(
                merchant_id=merchant.id,
                google_object_id=item.id,
                status=JobStatus.FAILED,
                last_error="GOOGLE_ACCESS_DENIED",
            )
        )

    async with browser() as platform, browser() as member:
        assert (await login(platform, admin.username)).is_success
        assert (await login(member, owner.username)).is_success
        assert (await member.get(WALLET + "/records")).status_code == 403
        result = await platform.get(
            WALLET + "/records",
            params={"provider": "GOOGLE", "branch_id": str(branches[0].id)},
        )
        assert result.status_code == 200, result.text
        [row] = result.json()["items"]
        assert row["save_link_generated"] and row["observation"] == "NOT_REPORTED"
        assert row["class_review"] == "APPROVED"
        assert row["customer_id"] == str(customer.id) and "object_id" not in row
        assert "Private fixture name" not in result.text
        assert (
            await platform.get(
                WALLET + "/records", params={"merchant_id": str(other.id)}
            )
        ).json()["total"] == 0
        summary = await platform.get(
            WALLET + "/summary", params={"merchant_id": str(merchant.id)}
        )
        assert summary.status_code == 200, summary.text
        assert (
            summary.json()["google_links"] == 1
            and summary.json()["google_reported_saved"] == 0
        )
        await redis.set(heartbeat_key(), datetime.now(timezone.utc).isoformat(), ex=20)
        try:
            assert (await platform.get(WALLET + "/summary")).json()[
                "worker_status"
            ] == "OPERATIONAL"
        finally:
            await redis.delete(heartbeat_key())
        async with factory() as db:
            failed = await db.scalar(
                select(WalletJob).where(WalletJob.status == JobStatus.FAILED)
            )
        assert (
            await platform.post(f"{WALLET}/jobs/{failed.id}/retry")
        ).status_code == 409
        monkeypatch.setattr(settings, "GOOGLE_WALLET_ENABLED", True)
        jobs = await platform.get(
            WALLET + "/jobs", params={"record_id": str(item.id), "status": "FAILED"}
        )
        assert jobs.status_code == 200, jobs.text
        assert jobs.json()["items"][0]["can_retry"]
        requests = await asyncio.gather(
            *(platform.post(f"{WALLET}/jobs/{failed.id}/retry") for _ in range(2))
        )
        assert sorted(response.status_code for response in requests) == [204, 409]
        all_jobs = (
            await platform.get(WALLET + "/jobs", params={"record_id": str(item.id)})
        ).json()
        assert {row["status"] for row in all_jobs["items"]} == {"PENDING", "FAILED"}


async def test_platform_marketing_filters_and_preserves_provider_restrictions(
    browser, factory, make_tenant, make_user, login
):
    tenant = await make_tenant("Campaign fixture")
    merchant, branches = tenant
    admin = await make_user("marketing-platform", role=RoleName.SUPER_ADMIN)
    owner = await make_user(
        "marketing-fixture", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    async with factory.begin() as db:
        campaign = Campaign(
            merchant_id=merchant.id,
            created_by_user_id=owner.id,
            title="Seasonal rewards",
            message="Fixture message",
            target_type=TargetType.BY_BRANCH,
            target_branch_id=branches[0].id,
        )
        db.add(campaign)
        chosen = await db.get(type(branches[0]), branches[0].id)
        chosen.latitude, chosen.longitude, chosen.proximity_enabled = 31, 35, True
    async with browser() as platform, browser() as member:
        assert (await login(platform, admin.username)).is_success
        assert (await login(member, owner.username)).is_success
        assert (await member.get(MARKETING + "/summary")).status_code == 403
        summary = await platform.get(
            MARKETING + "/summary", params={"merchant_id": str(merchant.id)}
        )
        assert summary.status_code == 200, summary.text
        assert summary.json()["states"] == {"DRAFT": 1}
        assert summary.json()["apple_marketing_supported"] is True
        assert summary.json()["apple_blocker"] == "APPLE_WALLET_DISABLED"
        campaigns = await platform.get(
            MARKETING + "/campaigns",
            params={"search": "Seasonal", "branch_id": str(branches[0].id)},
        )
        assert campaigns.status_code == 200 and campaigns.json()["total"] == 1, (
            campaigns.text
        )
        assert (
            await platform.get(MARKETING + "/campaigns", params={"provider": "APPLE"})
        ).json()["total"] == 0
        detail = await platform.get(f"{MARKETING}/campaigns/{campaign.id}")
        assert (
            detail.status_code == 200 and detail.json()["message"] == "Fixture message"
        ), detail.text
        locations = await platform.get(
            MARKETING + "/proximity", params={"merchant_id": str(merchant.id)}
        )
        assert locations.status_code == 200 and locations.json()["total"] == 1, (
            locations.text
        )
        assert (
            locations.json()["items"][0]["eligible"]
            and not locations.json()["items"][0]["google_available"]
        )
        now = datetime.now(timezone.utc)
        async with factory.begin() as db:
            completed = await db.get(Campaign, campaign.id)
            completed.status = CampaignStatus.COMPLETED
            completed.execution_key = uuid4()
            completed.started_at = now
            completed.completed_at = now
            for index, status in enumerate(
                (
                    RecipientStatus.ACCEPTED,
                    RecipientStatus.SKIPPED,
                    RecipientStatus.FAILED,
                )
            ):
                customer = Customer(
                    merchant_id=merchant.id,
                    registration_branch_id=branches[0].id,
                    full_name="Private test recipient",
                    phone=f"+1202555014{index}",
                )
                db.add(customer)
                await db.flush()
                db.add(
                    CampaignRecipient(
                        merchant_id=merchant.id,
                        campaign_id=campaign.id,
                        customer_id=customer.id,
                        google_status=status,
                        accepted_at=now if status == RecipientStatus.ACCEPTED else None,
                        last_error="Internal provider payload"
                        if status == RecipientStatus.FAILED
                        else None,
                    )
                )
        listing = await platform.get(
            MARKETING + "/campaigns",
            params={
                "date_from": "2020-01-01",
                "date_to": "2040-01-01",
                "status": "COMPLETED",
            },
        )
        assert listing.status_code == 200 and listing.json()["total"] == 1
        [row] = listing.json()["items"]
        assert (
            row["recipients"],
            row["accepted"],
            row["skipped"],
            row["failed"],
            row["pending"],
        ) == (3, 1, 1, 1, 0)
        detail = await platform.get(f"{MARKETING}/campaigns/{campaign.id}")
        assert detail.status_code == 200 and detail.json()["failure_counts"] == {
            "MARKETING_OPERATION_FAILED": 1
        }
        assert (
            "Internal provider payload" not in detail.text
            and "Private test recipient" not in listing.text
        )

from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text, update

from app.core.business_time import BUSINESS_ZONE
from app.features.authorization.registry import (
    CUSTOMERS_CREATE,
    LOYALTY_EARN,
    LOYALTY_TRANSACTIONS_VIEW,
    REWARDS_REDEEM,
    RoleName,
)
from app.features.customers.model import Customer
from app.features.loyalty.model import LoyaltyTransaction
from app.features.marketing.model import (
    Campaign,
    CampaignRecipient,
    CampaignStatus,
    DeliveryProvider,
    RecipientStatus,
    TargetType,
)
from app.features.subscriptions.model import (
    CoveredBranch,
    Payment,
    PaymentMethod,
    PaymentType,
    Plan,
    Subscription,
)
from app.features.users.model import User
from app.features.wallet.model import (
    GoogleClass,
    GoogleObject,
    JobStatus,
    WalletDevice,
    WalletJob,
    WalletPass,
    WalletRegistration,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
ROOT = "/api/v1/analytics"
LOYALTY = "/api/v1/my/loyalty"
REWARDS = "/api/v1/my/rewards"


async def report(client, path, **params):
    response = await client.get(ROOT + path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def award(client, person, branch, amount):
    data = {
        "customer_id": person,
        "branch_id": str(branch.id),
        "purchase_amount": amount,
    }
    preview = await client.post(LOYALTY + "/earn/preview", json=data)
    assert preview.status_code == 200, preview.text
    preview = preview.json()
    result = await client.post(
        LOYALTY + "/transactions",
        json={
            **data,
            "expected_balance_before": preview["balance_before"],
            "settings_version": preview["settings_version"],
            "idempotency_key": str(uuid4()),
        },
    )
    assert result.status_code == 201, result.text
    return result.json()


async def reverse(client, transaction, branch, *, redeem=False):
    response = await client.post(
        f"{LOYALTY}/transactions/{transaction['id']}/reversals",
        json={
            "branch_id": str(branch.id),
            "reason": "Fixture correction",
            "idempotency_key": str(uuid4()),
            "benefit_reversed_confirmed": redeem,
        },
    )
    assert response.status_code == 201, response.text


async def redeem(client, person, branch, reward):
    data = {"customer_id": person, "branch_id": str(branch.id), "reward_id": reward}
    preview = await client.post(REWARDS + "/redemptions/preview", json=data)
    assert preview.status_code == 200, preview.text
    response = await client.post(
        REWARDS + "/redemptions",
        json={
            **data,
            **{
                field: preview.json()[field]
                for field in ("settings_version", "reward_revision", "balance_revision")
            },
            "idempotency_key": str(uuid4()),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_reports_use_effective_transactions_execution_branch_and_attribution(
    browser, factory, make_tenant, make_user, login
):
    tenant = await make_tenant("Reporting")
    merchant, (east, west) = tenant
    foreign, branches = await make_tenant("Other Reporting")
    owner = await make_user(
        "reports-owner", tenant=tenant, role=RoleName.MERCHANT_OWNER
    )
    employee = await make_user("reports-employee", tenant=tenant)
    teammate = await make_user("reports-teammate", tenant=tenant)
    outsider = await make_user("reports-other", tenant=(foreign, branches))
    admin = await make_user("reports-admin", role=RoleName.SUPER_ADMIN)
    async with (
        browser() as staff,
        browser() as clerk,
        browser() as rival,
        browser() as platform,
        browser() as public,
    ):
        for client, actor in (
            (staff, owner),
            (clerk, employee),
            (rival, teammate),
            (platform, admin),
        ):
            assert (await login(client, actor.username)).status_code == 200
        permissions = [
            CUSTOMERS_CREATE,
            LOYALTY_EARN,
            LOYALTY_TRANSACTIONS_VIEW,
            REWARDS_REDEEM,
        ]
        for user in (employee, teammate):
            assert (
                await staff.put(
                    f"/api/v1/my/employees/{user.id}/permissions",
                    json={"permissions": permissions},
                )
            ).status_code == 200
        registered = await clerk.post(
            "/api/v1/my/customers",
            json={
                "full_name": "Tracked Member",
                "date_of_birth": "1990-02-28",
                "phone": "+12025550111",
            },
        )
        assert registered.status_code == 201, registered.text
        person = registered.json()["id"]
        response = await public.post(
            f"/api/v1/public/customers/enroll/{west.registration_code}",
            json={
                "full_name": "Self Registered",
                "date_of_birth": "1990-02-28",
                "phone": "+12025550112",
            },
        )
        assert response.status_code == 202
        cancelled = await award(clerk, person, east, "120")
        await reverse(staff, cancelled, east)
        assert (await award(rival, person, east, "1"))["points_delta"] == 0
        await award(staff, person, west, "60")
        assert (
            await staff.patch(LOYALTY + "/settings", json={"currency": "USD"})
        ).status_code == 200
        await award(clerk, person, east, "70")
        reward = (
            await staff.post(
                REWARDS,
                json={
                    "name_ar": "قهوة",
                    "name_en": "Coffee",
                    "points_required": 10,
                    "reward_type": "FREE_ITEM",
                },
            )
        ).json()
        redemption = await redeem(staff, person, west, reward["id"])
        assert len(redemption["allocations"]) == 2
        another = (
            await staff.post(
                REWARDS,
                json={
                    "name_ar": "اسم تجريبي",
                    "name_en": "Sample",
                    "replace_active_reward_id": reward["id"],
                    "points_required": 2,
                    "reward_type": "FREE_ITEM",
                },
            )
        ).json()
        await reverse(
            staff, await redeem(staff, person, west, another["id"]), west, redeem=True
        )
        assert (
            await staff.patch(
                f"{REWARDS}/{reward['id']}",
                json={"name_ar": "اسم تجريبي", "name_en": "Updated"},
            )
        ).status_code == 200
        data = await report(staff, "/merchant/overview")
        assert data["total_customers"] == 2 and data["new_customers"]["current"] == 2
        assert {
            name: data["activity"][name]["current"]
            for name in (
                "visits",
                "earned_points",
                "redeemed_points",
                "redemptions",
                "reversals",
            )
        } == {
            "visits": 3,
            "earned_points": 13,
            "redeemed_points": 10,
            "redemptions": 1,
            "reversals": 2,
        }
        assert {
            row["currency"]: Decimal(row["total"]["current"])
            for row in data["purchases"]
        } == {"USD": 70, "ILS": 61}
        workspace = await report(staff, "/merchant/dashboard")
        assert (
            workspace["total_customers"],
            workspace["new_customers"],
            workspace["active_branches"],
        ) == (2, 2, 2)
        assert (
            workspace["earned_points"],
            workspace["redeemed_points"],
            workspace["total_transactions"],
        ) == (13, 10, 8)
        assert {line["metric"] for line in workspace["charts"]} == {
            "earned_points",
            "redeemed_points",
        }
        assert workspace["recent_transactions"][0]["customer_name"] == "Tracked Member"
        assert workspace["recent_transactions"][0]["branch_name"] == west.name
        assert {
            row["transaction_type"] for row in workspace["recent_transactions"]
        } == {"EARN", "REDEEM", "REVERSAL"}
        scoped = await report(
            staff, "/merchant/dashboard", branch_id=east.id, preset="THIS_YEAR"
        )
        assert (
            scoped["total_customers"],
            scoped["new_customers"],
            scoped["active_branches"],
        ) == (1, 1, 1)
        assert (
            scoped["earned_points"],
            scoped["redeemed_points"],
            scoped["total_transactions"],
        ) == (7, 0, 4)
        assert (
            await staff.get(
                ROOT + "/merchant/dashboard", params={"branch_id": branches[0].id}
            )
        ).status_code == 404
        assert (
            await staff.get(
                ROOT + "/merchant/dashboard",
                params={
                    "preset": "CUSTOM_RANGE",
                    "start_date": "2020-01-01",
                    "end_date": "2021-01-01",
                },
            )
        ).status_code == 422
        empty = await report(
            staff,
            "/merchant/dashboard",
            preset="CUSTOM_RANGE",
            start_date="2020-01-01",
            end_date="2020-01-01",
        )
        assert (
            empty["new_customers"] == empty["total_transactions"] == 0
            and not empty["recent_transactions"]
        )
        assert (await clerk.get(ROOT + "/merchant/dashboard")).status_code == 403
        assert (await platform.get(ROOT + "/merchant/dashboard")).status_code == 403
        customer = await report(
            staff,
            "/merchant/customers",
            sort_by="spending",
            currency="USD",
            page_size=1,
        )
        assert (
            customer["behavior"]["engaged_customers"]
            == customer["behavior"]["repeat_customers"]
            == 1
        )
        assert customer["behavior"]["never_visited"] == 1
        assert (
            customer["customers"]["total"] == 2
            and customer["customers"]["items"][0]["id"] == person
        )
        assert "phone" not in customer["customers"]["items"][0]
        assert (
            await staff.get(
                ROOT + "/merchant/customers", params={"sort_by": "spending"}
            )
        ).status_code == 422
        assert (
            await staff.get(
                ROOT + "/merchant/branches", params={"branch_id": branches[0].id}
            )
        ).status_code == 404
        assert (
            await staff.get(
                ROOT + "/merchant/employees", params={"employee_id": outsider.id}
            )
        ).status_code == 404
        branches_report = await report(staff, "/merchant/branches")
        by_branch = {row["id"]: row for row in branches_report["performance"]["items"]}
        assert by_branch[str(east.id)]["activity"]["redeemed_points"]["current"] == 0
        assert by_branch[str(west.id)]["activity"]["redeemed_points"]["current"] == 10
        assert by_branch[str(west.id)]["registrations"]["current"] == 1
        assert Decimal(
            by_branch[str(west.id)]["contribution_percent"]["ILS"]
        ) == Decimal("98.36")
        assert sum(slot["visits"] for slot in branches_report["hours"]) == 3
        loyalty = await report(
            staff, "/merchant/loyalty", branch_id=east.id, preset="YESTERDAY"
        )
        assert (
            loyalty["activity"]["visits"]["current"] == 0
            and loyalty["outstanding_points"] == 3
        )
        loyalty = await report(staff, "/merchant/loyalty")
        assert loyalty["rewards"]["items"] == [
            {
                "reward_id": reward["id"],
                "name": "Coffee",
                "name_ar": "قهوة",
                "name_en": "Coffee",
                "count": 1,
            }
        ]
        ranked = await report(
            clerk, "/employee/leaderboard", metric="registrations", limit=1
        )
        assert ranked["own_rank"]["count"] == 1 and ranked["own_rank"]["is_me"]
        tie = await report(rival, "/employee/leaderboard", metric="visits", limit=1)
        other_tie = await report(
            clerk, "/employee/leaderboard", metric="visits", limit=1
        )
        assert tie["own_rank"]["rank"] == other_tie["own_rank"]["rank"] == 1
        assert tie["leaders"][0]["is_me"] != other_tie["leaders"][0]["is_me"]
        assert set(tie["leaders"][0]) == {"name", "rank", "count", "is_me"}
        personal = await report(clerk, "/employee/overview")
        assert (
            personal["registrations"] == personal["visits"] == 1
            and personal["earned_points"] == 7
        )
        assert "purchases" not in personal and all(
            item["name"] is None for item in personal["recent"]
        )
        assert (
            await clerk.get(
                ROOT + "/employee/leaderboard", params={"branch_id": west.id}
            )
        ).status_code == 404
        assert (await clerk.get(ROOT + "/admin/overview")).status_code == 403
        for section in ("finance", "coverage", "usage"):
            assert (
                await clerk.get(f"{ROOT}/admin/dashboard/{section}")
            ).status_code == 403
            assert (
                await staff.get(f"{ROOT}/admin/dashboard/{section}")
            ).status_code == 403
        dashboard_usage = await report(
            platform, "/admin/dashboard/usage", preset="LAST_90_DAYS"
        )
        charts = {
            series["metric"]: series["points"] for series in dashboard_usage["charts"]
        }
        assert sum(row["value"] for row in charts["visits"]) == 3
        assert sum(row["value"] for row in charts["earned_points"]) == 13
        assert sum(row["value"] for row in charts["redeemed_points"]) == 10
        assert sum(row["value"] for row in charts["redemptions"]) == 1
        assert sum(row["value"] for row in charts["new_customer_records"]) == 2
        assert dashboard_usage["current_points"] == 3
        assert [
            {"customers": row["customers"], "visits": row["effective_visits"]}
            for row in dashboard_usage["merchant_activity"]
        ] == [
            {"customers": 1, "visits": 3},
        ]
        assert "phone" not in str(dashboard_usage) and "Tracked Member" not in str(
            dashboard_usage
        )
        coverage = await report(platform, "/admin/dashboard/coverage")
        assert coverage["statuses"]["TRIAL"] == 4 and coverage["plans"]["TRIAL"] == 4
        empty_finance = await report(
            platform, "/admin/dashboard/finance", preset="LAST_12_MONTHS"
        )
        assert (
            Decimal(empty_finance["revenue"]["current"]) == 0
            and empty_finance["revenue"]["percentage"] is None
        )
        assert (
            empty_finance["payment_count"] == 0
            and empty_finance["average_payment"] is None
        )
        assert (
            await platform.get(
                ROOT + "/admin/dashboard/usage",
                params={
                    "preset": "CUSTOM_RANGE",
                    "start_date": "2020-01-01",
                    "end_date": "2025-01-01",
                },
            )
        ).status_code == 422
        assert (await clerk.get(ROOT + "/merchant/overview")).status_code == 403
        async with factory.begin() as db:
            await db.execute(
                update(User).where(User.id == employee.id).values(branch_id=west.id)
            )
        moved = await report(clerk, "/employee/overview")
        assert moved["branch_id"] == str(west.id) and moved["visits"] == 0
        original = await report(
            staff, "/merchant/employees", branch_id=east.id, employee_id=employee.id
        )
        assert original["performance"]["items"][0]["activity"]["visits"]["current"] == 1
        async with factory.begin() as db:
            await db.execute(
                update(Customer)
                .where(Customer.merchant_id == merchant.id)
                .values(is_active=False)
            )
            await db.execute(
                update(Subscription)
                .where(Subscription.merchant_id == merchant.id)
                .values(expires_at=func.clock_timestamp())
            )
        assert (await clerk.get(ROOT + "/employee/overview")).json()["detail"][
            "code"
        ] == "SUBSCRIPTION_EXPIRED"
        expired = await report(staff, "/merchant/overview")
        assert (
            expired["subscription"]["status"] == "EXPIRED"
            and expired["activity"]["visits"]["current"] == 3
        )
        platform_data = await report(
            platform, "/admin/overview", merchant_id=merchant.id
        )
        assert (
            platform_data["customer_records"] == 2
            and platform_data["statuses"]["EXPIRED"] == 1
        )
        assert len((await report(staff, "/merchant/recent", limit=3))["items"]) == 3
        async with factory() as db:
            assert (
                await db.scalar(select(func.count()).select_from(LoyaltyTransaction))
                == 8
            )


async def test_wallet_and_marketing_only_report_observed_records(
    browser, factory, make_tenant, make_user, login
):
    tenant = await make_tenant()
    merchant, (branch, _) = tenant
    owner = await make_user(
        "wallet-analytics-owner", tenant=tenant, role=RoleName.MERCHANT_OWNER
    )
    admin = await make_user("wallet-analytics-admin", role=RoleName.SUPER_ADMIN)
    now = datetime.now(timezone.utc) - timedelta(seconds=5)
    async with factory.begin() as db:
        first = Customer(
            merchant_id=merchant.id,
            registration_branch_id=branch.id,
            full_name="Both",
            phone="+12025550171",
        )
        second = Customer(
            merchant_id=merchant.id,
            registration_branch_id=branch.id,
            full_name="Prepared",
            phone="+12025550172",
        )
        program = GoogleClass(merchant_id=merchant.id, class_id="12.class-" + "f" * 32)
        db.add_all([first, second, program])
        await db.flush()
        apple = WalletPass(
            merchant_id=merchant.id,
            customer_id=first.id,
            serial_number="a" * 32,
            authentication_token="synthetic-marker",
        )
        saved = GoogleObject(
            merchant_id=merchant.id,
            class_ref=program.id,
            customer_id=first.id,
            object_id="12.object-" + "a" * 32,
            synced_tag=1,
            has_users=True,
            issued_at=now,
        )
        prepared = GoogleObject(
            merchant_id=merchant.id,
            class_ref=program.id,
            customer_id=second.id,
            object_id="12.object-" + "b" * 32,
        )
        device = WalletDevice(
            device_library_identifier="device-fixture", push_token="aa"
        )
        completed = Campaign(
            merchant_id=merchant.id,
            created_by_user_id=owner.id,
            title="Fixture",
            message="Fixture",
            target_type=TargetType.ALL_CUSTOMERS,
            delivery_provider=DeliveryProvider.BOTH,
            status=CampaignStatus.COMPLETED,
            execution_key=uuid4(),
            started_at=now,
            completed_at=now,
        )
        draft = Campaign(
            merchant_id=merchant.id,
            created_by_user_id=owner.id,
            title="Draft",
            message="Fixture",
            target_type=TargetType.SELECTED_CUSTOMERS,
        )
        db.add_all([apple, device, saved, prepared, completed, draft])
        await db.flush()
        db.add_all(
            [
                WalletRegistration(pass_id=apple.id, device_id=device.id),
                WalletJob(
                    merchant_id=merchant.id,
                    pass_id=apple.id,
                    status=JobStatus.FAILED,
                    last_error="provider-marker",
                ),
                WalletJob(
                    merchant_id=merchant.id,
                    google_object_id=saved.id,
                    status=JobStatus.PENDING,
                    next_attempt_at=now,
                ),
                CampaignRecipient(
                    merchant_id=merchant.id,
                    campaign_id=completed.id,
                    customer_id=first.id,
                    google_status=RecipientStatus.SKIPPED,
                    apple_status=RecipientStatus.ACCEPTED,
                    apple_accepted_at=now,
                    apple_pass_tag=apple.update_tag,
                ),
                CampaignRecipient(
                    merchant_id=merchant.id, campaign_id=draft.id, customer_id=first.id
                ),
            ]
        )
    async with browser() as staff, browser() as platform:
        assert (await login(staff, owner.username)).status_code == 200
        assert (await login(platform, admin.username)).status_code == 200
        wallet = await report(staff, "/merchant/wallet")
        assert wallet == await report(
            platform, "/admin/wallet", merchant_id=merchant.id
        )
        assert wallet["distinct_customers"] == wallet["google_objects"] == 2
        assert (
            wallet["google_prepared_only"]
            == wallet["google_reported_saved"]
            == wallet["google_provisioned"]
            == 1
        )
        assert (
            wallet["apple_passes_with_device_registration"]
            == wallet["pending"]
            == wallet["failed"]
            == 1
        )
        assert wallet["worker_health"] == "UNKNOWN" and not wallet["google_enabled"]
        assert all(
            marker not in repr(wallet)
            for marker in ("synthetic-marker", "provider-marker", "device-fixture")
        )
        campaigns = await report(staff, "/merchant/marketing")
        assert (
            campaigns["total_campaigns"] == 2
            and campaigns["targeted_recipients"]
            == campaigns["distinct_targeted_customers"]
            == 1
        )
        assert campaigns["statuses"]["DRAFT"] == campaigns["statuses"]["COMPLETED"] == 1
        assert (
            campaigns["google"]["accepted"] == 0
            and campaigns["google"]["skipped"] == 1
            and campaigns["apple"]["accepted"] == 1
            and campaigns["apple"]["skipped"] == 0
        )
        assert (await report(staff, "/merchant/marketing", status="DRAFT"))[
            "targeted_recipients"
        ] == 0
        assert (
            await staff.get(ROOT + "/merchant/wallet", params={"merchant_id": uuid4()})
        ).status_code == 404


async def test_admin_empty_and_confirmed_revenue_contract(
    browser, make_tenant, make_user, login
):
    merchant, branches = await make_tenant(subscribed=False)
    user = await make_user("revenue-analytics-admin", role=RoleName.SUPER_ADMIN)
    async with browser() as client:
        assert (await login(client, user.username)).status_code == 200
        empty = await report(client, "/admin/merchants", preset="YESTERDAY")
        assert Decimal(empty["financial"]["selected"]["current"]) == 0
        assert (
            empty["financial"]["average_per_paying_merchant"] is None
            and empty["financial"]["on_time_renewal_rate"] is None
        )
        assert (
            await client.get(ROOT + "/admin/overview", params={"merchant_id": uuid4()})
        ).status_code == 404
        root = f"/api/v1/merchants/{merchant.id}/subscription/purchase"
        payload = {
            "subscription_type": "ANNUAL",
            "payment_type": "NEW_SUBSCRIPTION",
            "branch_ids": [str(branches[0].id)],
            "agreed_price": "350.00",
        }
        quote = await client.post(root + "/preview", json=payload)
        assert quote.status_code == 200, quote.text
        purchase = await client.post(
            root,
            json={
                **payload,
                "payment": {
                    "idempotency_key": str(uuid4()),
                    "quote": quote.json()["quote"],
                    "quoted_at": quote.json()["quoted_at"],
                    "method": "CASH",
                    "amount": "350.00",
                    "paid_at": (
                        datetime.now(timezone.utc) - timedelta(seconds=1)
                    ).isoformat(),
                },
            },
        )
        assert purchase.status_code == 201, purchase.text
        translated = await client.patch(
            f"/api/v1/merchants/{merchant.id}",
            json={
                "name_en": "Revenue Shop",
                "name_ar": "متجر الإيرادات",
            },
        )
        assert translated.status_code == 200, translated.text
        finance = await report(
            client,
            "/admin/merchants",
            subscription_status="ACTIVE",
            preset="ALL_TIME",
            sort_by="name",
            sort_language="ar",
        )
        assert (
            finance["merchants"]["total"] == 1
            and finance["financial"]["paying_merchants"] == 1
        )
        assert finance["merchants"]["items"][0]["name_ar"] == "متجر الإيرادات"
        assert (
            Decimal(finance["financial"]["selected"]["current"])
            == Decimal(finance["financial"]["average_per_paying_merchant"])
            == 350
        )
        assert Decimal(finance["financial"]["discounts"]) == 50
        assert finance["financial"]["selected"]["previous"] is None
        assert (await report(client, "/admin/overview"))["annual"] == 1
        assert any(
            item["kind"] == "NEW_SUBSCRIPTION" and item["name_ar"] == "متجر الإيرادات"
            for item in (await report(client, "/admin/recent"))["items"]
        )
        for language, search in (("ar", "الإيرادات"), ("en", "Revenue")):
            result = await client.get(
                "/api/v1/subscriptions/merchants",
                params={
                    "search": search,
                    "sort_by": "name",
                    "sort_language": language,
                },
            )
            assert result.status_code == 200 and result.json()["total"] == 1
            assert result.json()["items"][0]["name_en"] == "Revenue Shop"


async def test_revenue_uses_confirmed_record_cohort_and_renewal_requires_continuity(
    browser, factory, make_tenant, make_user, login
):
    uninterrupted, branches = await make_tenant(subscribed=False)
    interrupted, other_branches = await make_tenant(subscribed=False)
    await make_tenant()  # A trial is outside the paid expiration and payment cohorts.
    admin = await make_user("analytics-continuity", role=RoleName.SUPER_ADMIN)
    cutoff = datetime.now(timezone.utc) - timedelta(days=2)
    now = datetime.now(timezone.utc)

    async with factory.begin() as db:
        for merchant, branch, gap in (
            (uninterrupted, branches[0], 0),
            (interrupted, other_branches[0], 1),
        ):
            for start, end, type_, paid_at, amount in (
                (
                    cutoff - timedelta(days=180),
                    cutoff,
                    PaymentType.NEW_SUBSCRIPTION,
                    cutoff - timedelta(days=180),
                    250,
                ),
                (
                    cutoff + timedelta(days=gap),
                    cutoff + timedelta(days=180),
                    PaymentType.RENEWAL,
                    cutoff - timedelta(days=1)
                    if gap == 0
                    else cutoff - timedelta(days=60),
                    200,
                ),
            ):
                period_id = uuid4()
                db.add(
                    Subscription(
                        id=period_id,
                        merchant_id=merchant.id,
                        subscription_type=Plan.SEMI_ANNUAL,
                        starts_at=start,
                        expires_at=end,
                        branch_count=1,
                        original_price=250,
                        final_price=amount,
                        pricing_snapshot={"currency": "USD"},
                        created_by=admin.id,
                    )
                )
                await db.flush()
                db.add(
                    CoveredBranch(
                        subscription_id=period_id,
                        merchant_id=merchant.id,
                        branch_id=branch.id,
                    )
                )
                await db.flush()
                db.add(
                    Payment(
                        merchant_id=merchant.id,
                        subscription_id=period_id,
                        payment_type=type_,
                        payment_method=PaymentMethod.CASH,
                        original_amount=250,
                        amount=amount,
                        paid_at=paid_at,
                        recorded_by=admin.id,
                        idempotency_key=uuid4(),
                        request_fingerprint="a" * 64,
                        pricing_snapshot={"currency": "USD"},
                    )
                )
                if gap == 1 and type_ is PaymentType.RENEWAL:
                    db.add(
                        Payment(
                            merchant_id=merchant.id,
                            subscription_id=period_id,
                            branch_id=branch.id,
                            payment_type=PaymentType.BRANCH_UPGRADE,
                            payment_method=PaymentMethod.CASH,
                            original_amount=0,
                            amount=0,
                            paid_at=now - timedelta(seconds=1),
                            recorded_by=admin.id,
                            idempotency_key=uuid4(),
                            request_fingerprint="b" * 64,
                            pricing_snapshot={"currency": "USD"},
                        )
                    )
    async with browser() as client:
        assert (await login(client, admin.username)).status_code == 200
        result = (await report(client, "/admin/merchants"))["financial"]
        assert (
            result["eligible_expirations"] == 2 and result["contiguous_renewals"] == 1
        )
        assert (
            Decimal(result["on_time_renewal_rate"]) == 50
            and Decimal(result["all_time"]) == 900
        )
        assert (
            result["paying_merchants"] == 2
            and Decimal(result["average_per_paying_merchant"]) == 100
        )
        assert {
            kind: Decimal(amount) for kind, amount in result["by_type"].items()
        } == {
            "NEW_SUBSCRIPTION": 0,
            "RENEWAL": 200,
            "BRANCH_UPGRADE": 0,
        }


async def test_calendar_cutoffs_returning_customers_and_unknown_purchase_amounts(
    browser, factory, make_tenant, make_user, login
):
    tenant = await make_tenant()
    merchant, (east, west) = tenant
    owner = await make_user(
        "calendar-analytics", tenant=tenant, role=RoleName.MERCHANT_OWNER
    )
    today = datetime.now(BUSINESS_ZONE).date()
    start = datetime.combine(
        today - timedelta(days=1), time.min, BUSINESS_ZONE
    ).astimezone(timezone.utc)
    end = datetime.combine(today, time.min, BUSINESS_ZONE).astimezone(timezone.utc)
    async with factory.begin() as db:
        person = Customer(
            merchant_id=merchant.id,
            registration_branch_id=west.id,
            full_name="Historical Member",
            phone="+12025550183",
            created_at=start - timedelta(days=90),
            is_active=False,
        )
        db.add(person)
        await db.flush()
        for at, amount in (
            (start - timedelta(microseconds=1), 5),
            (start, None),
            (start + timedelta(hours=1), 0),
            (end, 99),
        ):
            identity = uuid4()
            await db.execute(
                text("""
                INSERT INTO loyalty_transactions (id,merchant_id,branch_id,customer_id,actor_user_id,transaction_type,purchase_amount,
                    currency,points_delta,balance_before,balance_after,settings_snapshot,idempotency_key,request_hash,created_at)
                VALUES (:id,:merchant,:branch,:person,:actor,'EARN',:amount,'USD',0,0,0,'{}',:id,repeat('a',64),:at)
            """),
                {
                    "id": identity,
                    "merchant": merchant.id,
                    "branch": east.id,
                    "person": person.id,
                    "actor": owner.id,
                    "amount": amount,
                    "at": at,
                },
            )
            await db.execute(
                text(
                    "INSERT INTO loyalty_transaction_allocations VALUES (:merchant,:id,:branch,0)"
                ),
                {"merchant": merchant.id, "id": identity, "branch": east.id},
            )
    async with browser() as client:
        assert (await login(client, owner.username)).status_code == 200
        options = {"preset": "YESTERDAY", "branch_id": east.id}
        data = await report(client, "/merchant/customers", **options)
        assert (
            data["new_customers"]["current"] == 0
            and data["behavior"]["returning_customers"] == 1
        )
        assert (
            data["behavior"]["repeat_customers"] == 1
            and Decimal(data["behavior"]["average_visits"]) == 2
        )
        spending = data["purchases"][0]
        assert spending["count"] == 1 and Decimal(spending["total"]["current"]) == 0
        assert (
            Decimal(spending["total"]["previous"]) == 5
            and Decimal(spending["average_purchase"]) == 0
        )
        assert data["customers"]["items"][0]["registration_branch_id"] == str(west.id)
        result = await report(client, "/merchant/overview", **options)
        assert (
            result["activity"]["visits"]["current"] == 2
            and result["activity"]["visits"]["previous"] == 1
        )

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from time import perf_counter
from uuid import uuid4

import pytest
from sqlalchemy import event, func, select, text, update
from sqlalchemy.exc import IntegrityError

from app.core.business_time import BUSINESS_ZONE
from app.features.authorization.registry import RoleName
from app.features.branches.model import Branch
from app.features.marketing.model import Campaign, CampaignStatus, TargetType
from app.features.marketing.worker import start_due
from app.features.merchants.model import Merchant
from app.features.subscriptions.access import coverage_query
from app.features.subscriptions.model import (
    CoveredBranch,
    Payment,
    PaymentMethod,
    PaymentType,
    Plan,
    Subscription,
)
from app.features.subscriptions.pricing import calendar_end, trial_end
from app.features.subscriptions.transition import process_expirations

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
MY = "/api/v1/my/subscription"
ADMIN = "/api/v1/subscriptions"


def service_path(merchant):
    return f"/api/v1/merchants/{merchant.id}/subscription"


def purchase_body(branches, *, plan="ANNUAL", kind="NEW_SUBSCRIPTION", agreed=None):
    return {
        "subscription_type": plan,
        "payment_type": kind,
        "branch_ids": [str(branch.id) for branch in branches],
        "agreed_price": agreed,
    }


def confirm_body(raw, quote, *, amount=None, key=None, method="CASH"):
    return {
        **raw,
        "payment": {
            "quote": quote["quote"],
            "quoted_at": quote["quoted_at"],
            "idempotency_key": str(key or uuid4()),
            "method": method,
            "amount": amount if amount is not None else quote["final_price"],
            "paid_at": (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat(),
        },
    }


async def preview(client, endpoint, payload):
    response = await client.post(endpoint + "/preview", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


async def paid_period(db, merchant, actor, branches, starts):
    period = Subscription(
        merchant_id=merchant.id,
        subscription_type=Plan.ANNUAL,
        starts_at=starts,
        expires_at=calendar_end(starts, Plan.ANNUAL),
        branch_count=len(branches),
        original_price=400,
        final_price=350,
        pricing_snapshot={"currency": "USD"},
        created_by=actor.id,
    )
    db.add(period)
    await db.flush()
    db.add_all(
        CoveredBranch(
            merchant_id=merchant.id, subscription_id=period.id, branch_id=branch.id
        )
        for branch in branches
    )
    db.add(
        Payment(
            merchant_id=merchant.id,
            subscription_id=period.id,
            payment_type=PaymentType.NEW_SUBSCRIPTION,
            payment_method=PaymentMethod.BANK_TRANSFER,
            original_amount=400,
            amount=350,
            paid_at=starts,
            recorded_by=actor.id,
            idempotency_key=uuid4(),
            request_fingerprint="f" * 64,
            pricing_snapshot={"currency": "USD"},
        )
    )
    return period


async def test_default_and_dynamic_pricing_immutable_payments(
    browser, factory, make_tenant, make_user, login
):
    merchant, branches = await make_tenant("Pricing fixture", subscribed=False)
    admin = await make_user("billing-price", role=RoleName.SUPER_ADMIN)
    async with factory.begin() as db:
        for n in range(4):
            branches.append(
                Branch(
                    name=f"Extra {n}",
                    address=f"{n} Fixture Street",
                    merchant_id=merchant.id,
                )
            )
        db.add_all(branches[2:])
    endpoint = service_path(merchant) + "/purchase"
    async with browser() as client:
        assert (await login(client, admin.username)).status_code == 200
        for plan, total in (("SEMI_ANNUAL", 250), ("ANNUAL", 400)):
            for branch in branches[:2]:
                quote = await preview(
                    client, endpoint, purchase_body([branch], plan=plan)
                )
                assert (
                    Decimal(quote["original_price"])
                    == Decimal(quote["final_price"])
                    == total
                )
                assert (
                    quote["currency"] == "USD" and not quote["custom_pricing_required"]
                )
        ordered = sorted(branches, key=lambda branch: (branch.created_at, branch.id))
        custom = await preview(client, endpoint, purchase_body([ordered[-1]]))
        assert (
            custom["custom_pricing_required"]
            and custom["original_price"] is None
            and custom["final_price"] is None
        )
        invalid = await client.patch(
            ADMIN + "/settings", json={"annual_base_price": "1.234"}
        )
        assert invalid.status_code == 422
        body = purchase_body(branches[:1], agreed="350.00")
        before = await preview(client, endpoint, body)
        settings = await client.patch(
            ADMIN + "/settings",
            json={"annual_base_price": "450.00", "auto_pricing_max_branches": 4},
        )
        assert settings.status_code == 200, settings.text
        rejected = await client.post(endpoint, json=confirm_body(body, before))
        assert (
            rejected.status_code == 409
            and rejected.json()["detail"]["code"] == "STALE_PRICE_QUOTE"
        )
        quote = await preview(client, endpoint, body)
        assert Decimal(quote["discount"]) == 100
        incorrect = await client.post(
            endpoint, json=confirm_body(body, quote, amount="349.00")
        )
        assert (
            incorrect.status_code == 422
            and incorrect.json()["detail"]["code"] == "PAYMENT_AMOUNT_MISMATCH"
        )
        response = await client.post(endpoint, json=confirm_body(body, quote))
        assert response.status_code == 201, response.text
        payment = response.json()["payment"]
        assert (
            Decimal(payment["amount"]) == 350
            and Decimal(payment["original_amount"]) == 450
        )
        assert (
            await client.patch(ADMIN + "/settings", json={"annual_base_price": "500"})
        ).status_code == 200
        assert (await client.get(f"{ADMIN}/payments/{payment['id']}")).json()[
            "original_amount"
        ] == "450.00"
        custom_body = purchase_body([ordered[-1]], agreed="920.00")
        custom_quote = await preview(client, endpoint, custom_body)
        assert (
            custom_quote["custom_pricing_required"]
            and custom_quote["original_price"] is None
        )
        confirmed = await client.post(
            endpoint,
            json=confirm_body(custom_body, custom_quote, method="BANK_TRANSFER"),
        )
        assert confirmed.status_code == 201, confirmed.text
        assert confirmed.json()["payment"]["original_amount"] is None
        assert Decimal(confirmed.json()["payment"]["discount"]) == 0
        report = await client.get(ADMIN + "/analytics")
        assert report.status_code == 200, report.text
        totals = report.json()
        assert (
            Decimal(totals["revenue"]) == 1270 and Decimal(totals["discounts"]) == 100
        )
        assert totals["payment_count"] == 2 and totals["renewal_count"] == 0
        assert totals["statuses"]["ACTIVE"] == 1 and totals["covered_branches"] == 2
        assert Decimal(totals["revenue_by_method"]["BANK_TRANSFER"]) == 920
        assert (
            len(totals["monthly_revenue"]) == 1
            and len(totals["revenue_by_merchant"]["items"]) == 1
        )
        page = await client.get(
            f"{ADMIN}/payments",
            params={"payment_method": "CASH", "search": "Pricing", "page_size": 1},
        )
        assert (
            page.status_code == 200 and page.json()["items"][0]["id"] == payment["id"]
        )
    with pytest.raises(IntegrityError):
        async with factory.begin() as db:
            await db.execute(update(Payment).values(amount=900))


@pytest.mark.parametrize("reverse_order", [False, True])
async def test_additional_price_requires_another_confirmed_enabled_branch(
    browser, factory, make_tenant, make_user, login, reverse_order
):
    merchant, branches = await make_tenant("Pricing eligibility", subscribed=False)
    trial_branch, target = sorted(
        branches,
        key=lambda branch: (branch.created_at, branch.id),
        reverse=reverse_order,
    )
    _, foreign = await make_tenant("Separate merchant", subscribed=False)
    admin = await make_user("pricing-eligibility", role=RoleName.SUPER_ADMIN)
    root = service_path(merchant)
    endpoint = root + "/purchase"
    now = datetime.now(timezone.utc)
    async with factory.begin() as db:
        foreign_merchant = await db.get(Merchant, foreign[0].merchant_id)
        await paid_period(
            db, foreign_merchant, admin, foreign[:1], now - timedelta(days=7)
        )
        paid_branch = Branch(
            merchant_id=merchant.id,
            name="Third branch",
            address="Third Street",
            created_at=now + timedelta(seconds=1),
        )
        db.add(paid_branch)
        await db.flush()
        await paid_period(db, merchant, admin, [paid_branch], now - timedelta(days=400))
        await paid_period(db, merchant, admin, [paid_branch], now + timedelta(days=3))
    async with browser() as client:
        assert (await login(client, admin.username)).status_code == 200
        trial = await client.post(
            root + "/trial", json={"branch_ids": [str(trial_branch.id)]}
        )
        assert trial.status_code == 201
        first = purchase_body([trial_branch])
        future = await preview(client, endpoint, first)
        activation = purchase_body([target])
        standard = await preview(client, endpoint, activation)
        assert future["final_price"] == standard["final_price"] == "400.00"
        payment = await client.post(
            endpoint, json=confirm_body(first, future, amount="200")
        )
        assert (
            payment.status_code == 422
            and payment.json()["detail"]["code"] == "PAYMENT_AMOUNT_MISMATCH"
        )
        assert (
            await preview(client, endpoint, purchase_body([target], plan="SEMI_ANNUAL"))
        )["final_price"] == "250.00"
        saved = await client.post(endpoint, json=confirm_body(first, future))
        assert saved.status_code == 201, saved.text
        initial_payment = saved.json()["payment"]
        assert saved.json()["subscription"]["starts_at"] == trial.json()["expires_at"]
        assert saved.json()["subscription"]["expires_at"] == future["expires_at"]
        assert (await client.get(root + f"/branches/{trial_branch.id}")).json()[
            "status"
        ] == "TRIAL"
        stale = await client.post(endpoint, json=confirm_body(activation, standard))
        assert (
            stale.status_code == 409
            and stale.json()["detail"]["code"] == "STALE_PRICE_QUOTE"
        )
        discounted = await preview(client, endpoint, activation)
        assert discounted["final_price"] == "200.00"
        assert (
            await client.patch(
                ADMIN + "/settings", json={"semiannual_extra_branch_price": "130.00"}
            )
        ).status_code == 200
        assert (
            await preview(client, endpoint, purchase_body([target], plan="SEMI_ANNUAL"))
        )["final_price"] == "130.00"
        discounted = await preview(client, endpoint, activation)
        assert (
            await client.post(endpoint, json=confirm_body(activation, discounted))
        ).status_code == 201
        # The target's own active paid coverage cannot qualify its renewal.
        assert (
            await client.put(
                f"/api/v1/merchants/{merchant.id}/branches/{trial_branch.id}/status",
                json={"is_active": False},
            )
        ).status_code == 200
        renewal = purchase_body([target], kind="RENEWAL")
        assert Decimal((await preview(client, endpoint, renewal))["final_price"]) == 400
        third = purchase_body([trial_branch], kind="RENEWAL")
        assert (
            await client.put(
                f"/api/v1/merchants/{merchant.id}/branches/{trial_branch.id}/status",
                json={"is_active": True},
            )
        ).status_code == 200
        eligible = await preview(client, endpoint, third)
        assert Decimal(eligible["final_price"]) == 200
        assert (
            await client.post(endpoint, json=confirm_body(third, eligible))
        ).status_code == 201
        assert (
            await client.patch(
                ADMIN + "/settings", json={"annual_extra_branch_price": "215.00"}
            )
        ).status_code == 200
        discounted = await preview(client, endpoint, renewal)
        assert discounted["final_price"] == "215.00"
        assert (
            await client.put(
                f"/api/v1/merchants/{merchant.id}/branches/{trial_branch.id}/status",
                json={"is_active": False},
            )
        ).status_code == 200
        stale = await client.post(endpoint, json=confirm_body(renewal, discounted))
        assert (
            stale.status_code == 409
            and stale.json()["detail"]["code"] == "STALE_PRICE_QUOTE"
        )
        assert Decimal((await preview(client, endpoint, renewal))["final_price"]) == 400
        immutable = (
            await client.get(f"{ADMIN}/payments/{initial_payment['id']}")
        ).json()
        assert immutable["amount"] == initial_payment["amount"] == "400.00"


async def test_merchant_branch_history_remains_visible_when_branch_operations_expire(
    browser, factory, make_tenant, make_user, login
):
    tenant = await make_tenant("Independent branch eligibility", subscribed=False)
    merchant, (expired, covered) = tenant
    _, (foreign, _) = await make_tenant("Foreign branch")
    owner = await make_user(
        "scope-billing-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    admin = await make_user("scope-billing-admin", role=RoleName.SUPER_ADMIN)
    async with factory.begin() as db:
        await paid_period(
            db,
            merchant,
            admin,
            [expired],
            datetime.now(timezone.utc) - timedelta(days=400),
        )
    async with browser() as staff, browser() as platform:
        assert (await login(staff, owner.username)).status_code == 200
        assert (await login(platform, admin.username)).status_code == 200
        assert (
            await platform.post(
                service_path(merchant) + "/trial",
                json={"branch_ids": [str(covered.id)]},
            )
        ).status_code == 201
        details = (
            await staff.get(
                MY + "/branches", params={"branch_id": expired.id, "page_size": 1}
            )
        ).json()
        row = details["items"][0]
        assert (
            row["branch_id"],
            row["status"],
            row["is_active"],
            row["remaining_days"],
        ) == (str(expired.id), "EXPIRED", True, 0)
        assert (
            row["address"] == expired.address and row["starts_at"] < row["expires_at"]
        )
        assert (
            await staff.get(MY + "/branches", params={"branch_id": foreign.id})
        ).status_code == 404
        assert (
            await staff.get(MY + "/payments", params={"branch_id": expired.id})
        ).json()["total"] == 1
        assert (await staff.get(f"/api/v1/my/branches/{expired.id}")).status_code == 200
        assert (
            await staff.put(
                f"/api/v1/merchants/{merchant.id}/branches/{expired.id}/status",
                json={"is_active": True},
            )
        ).status_code == 403
        for branch, expected in ((expired, 403), (covered, 201)):
            registered = await staff.post(
                "/api/v1/my/customers",
                json={
                    "full_name": "Sample Member",
                    "phone": "+12025550147",
                    "date_of_birth": "2000-02-29",
                    "registration_branch_id": str(branch.id),
                },
            )
            assert registered.status_code == expected, registered.text
        payload = {"customer_id": registered.json()["id"], "branch_id": str(expired.id)}
        assert (
            await staff.post(
                "/api/v1/my/loyalty/earn/preview",
                json={**payload, "purchase_amount": "100"},
            )
        ).status_code == 403
        assert (
            await staff.post("/api/v1/my/rewards/redemptions/preview", json=payload)
        ).status_code == 403
        assert (
            await staff.post(
                "/api/v1/my/loyalty/earn/preview",
                json={
                    **payload,
                    "branch_id": str(covered.id),
                    "purchase_amount": "100",
                },
            )
        ).status_code == 200


async def test_trial_preserved_and_multiple_prepayments_are_contiguous(
    browser, factory, make_tenant, make_user, login
):
    tenant = await make_tenant("Renewal fixture", subscribed=False)
    merchant, branches = tenant
    admin = await make_user("renew-billing", role=RoleName.SUPER_ADMIN)
    owner = await make_user("renew-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    root = service_path(merchant)
    async with browser() as client, browser() as member:
        assert (await login(client, admin.username)).status_code == 200
        assert (await login(member, owner.username)).status_code == 200
        assert (await member.get(MY)).json()["status"] == "INACTIVE"
        assert (await member.post(root + "/trial", json={})).status_code == 403
        trial = await client.post(
            root + "/trial", json={"days": 9, "branch_ids": [str(branches[0].id)]}
        )
        assert trial.status_code == 201, trial.text
        trial = trial.json()
        extended = await client.post(
            root + "/trial/extension",
            json={"days": 4, "branch_id": str(branches[0].id)},
        )
        assert extended.status_code == 200, extended.text
        assert datetime.fromisoformat(
            extended.json()["expires_at"]
        ) > datetime.fromisoformat(trial["expires_at"])
        body = purchase_body(branches[:1], plan="SEMI_ANNUAL")
        quote = await preview(client, root + "/purchase", body)
        first = await client.post(root + "/purchase", json=confirm_body(body, quote))
        assert first.status_code == 201, first.text
        period = first.json()["subscription"]
        assert period["starts_at"] == extended.json()["expires_at"]
        assert (
            await client.post(
                root + "/trial/extension",
                json={"days": 2, "branch_id": str(branches[0].id)},
            )
        ).json()["detail"]["code"] == "PREPAID_COVERAGE_CONFLICT"
        for plan in ("ANNUAL", "SEMI_ANNUAL"):
            renewal = purchase_body(branches[:1], plan=plan, kind="RENEWAL")
            next_quote = await preview(client, root + "/purchase", renewal)
            data = confirm_body(renewal, next_quote, method="BANK_TRANSFER")
            results = await asyncio.gather(
                *(client.post(root + "/purchase", json=data) for _ in range(2))
            )
            assert [result.status_code for result in results] == [201, 201], [
                result.text for result in results
            ]
            assert (
                results[0].json()["payment"]["id"] == results[1].json()["payment"]["id"]
            )
            following = results[0].json()["subscription"]
            assert (
                following["starts_at"] == period["expires_at"]
                and following["branch_count"] == 1
            )
            period = following
        snapshot = (await member.get(MY)).json()
        assert snapshot["status"] == "TRIAL" and len(snapshot["covered_branches"]) == 1
        assert (
            snapshot["coverage_ends_at"] == period["expires_at"]
            and snapshot["reminder"] is None
        )
        assert (
            await client.get(
                ADMIN + "/merchants",
                params={"status": "TRIAL", "remaining_days_max": 30},
            )
        ).json()["total"] == 0
        assert (await member.get(MY + "/payments")).json()["total"] == 3
        assert (await member.get(MY + "/periods")).json()["total"] == 4
        first_payment = first.json()["payment"]
        matched_payment = await member.get(
            MY + "/payments", params={"search": first_payment["id"]}
        )
        assert matched_payment.status_code == 200
        assert [item["id"] for item in matched_payment.json()["items"]] == [
            first_payment["id"]
        ]
        matched_period = await client.get(
            ADMIN + "/periods", params={"search": first.json()["subscription"]["id"]}
        )
        assert matched_period.status_code == 200 and matched_period.json()["total"] == 1
        coverage_url = "/api/v1/analytics/admin/dashboard/coverage"
        report = (await client.get(coverage_url)).json()
        assert (
            report["statuses"]["TRIAL"] == 1
            and report["prepaid_branches"] == report["trial_endings"] == 1
        )
        assert report["upcoming"]["30"] == 0 and not report["attention"]
        assert (
            await client.post(
                root + "/trial", json={"days": 3, "branch_ids": [str(branches[1].id)]}
            )
        ).status_code == 201
        eligible = (await client.get(coverage_url)).json()
        assert eligible["upcoming"]["7"] == 1
        assert [item["branch_id"] for item in eligible["attention"]] == [
            str(branches[1].id)
        ]
        assert (
            await client.put(
                f"/api/v1/merchants/{merchant.id}/branches/{branches[1].id}/status",
                json={"is_active": False},
            )
        ).status_code == 200
        summary = (await client.get(ADMIN + "/branches/summary")).json()
        checked = (await client.get(coverage_url)).json()
        assert checked["statuses"]["TRIAL"] == summary["trial"] == 2
        assert checked["disabled_branches"] == summary["administratively_disabled"] == 1
        assert checked["upcoming"] == summary["upcoming"] and not checked["attention"]
        listing = (
            await client.get(ADMIN + "/branches", params={"remaining_days_max": 7})
        ).json()
        assert listing["total"] == 0
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(Payment)) == 3


async def test_independent_batch_renews_existing_branch_and_starts_uncovered_branch(
    browser,
    factory,
    make_tenant,
    make_user,
    login,
    monkeypatch,
):
    from app.features.analytics import dashboard
    from app.features.analytics.period import Preset, resolve
    from app.features.analytics.schema import DashboardFilters
    from app.features.subscriptions import route, service
    from app.features.subscriptions.access import SubscriptionRule

    tenant = await make_tenant("Independent batch", subscribed=False)
    merchant, branches = tenant
    _, foreign_branches = await make_tenant(subscribed=False)
    admin = await make_user("branch-billing", role=RoleName.SUPER_ADMIN)
    owner = await make_user(
        "branch-billing-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    outside = await make_user(
        "branch-billing-outside",
        role=RoleName.MERCHANT_OWNER,
        tenant=(await make_tenant(subscribed=False)),
    )
    clock = datetime(2026, 12, 24, 10, tzinfo=timezone.utc)

    async def frozen(_db):
        return clock

    monkeypatch.setattr(service, "db_now", frozen)
    async with factory.begin() as db:
        current = await paid_period(db, merchant, admin, branches[:1], clock)
    root = service_path(merchant)
    endpoint = root + "/purchase/batch"
    payload = {
        "branches": [
            {"branch_id": str(branch.id), "subscription_type": "ANNUAL"}
            for branch in branches
        ]
    }
    async with browser() as client, browser() as member, browser() as outsider:
        assert (await login(client, admin.username)).status_code == 200
        assert (await login(member, owner.username)).status_code == 200
        assert (await login(outsider, outside.username)).status_code == 200
        assert (
            await member.post(endpoint + "/preview", json=payload)
        ).status_code == 403
        foreign = {
            "branches": [
                payload["branches"][0],
                {
                    "branch_id": str(foreign_branches[0].id),
                    "subscription_type": "ANNUAL",
                },
            ]
        }
        assert (
            await client.post(endpoint + "/preview", json=foreign)
        ).status_code == 404
        assert (
            await client.post(root + "/purchase/preview", json=purchase_body(branches))
        ).status_code == 422
        assert (
            await client.post(
                f"{root}/periods/{current.id}/upgrade/preview",
                json={"branch_id": str(branches[1].id)},
            )
        ).status_code == 410
        quote = await preview(client, endpoint, payload)
        assert Decimal(quote["total"]) == 600
        by_branch = {entry["branch"]["id"]: entry for entry in quote["branches"]}
        first = by_branch[str(branches[0].id)]
        second = by_branch[str(branches[1].id)]
        assert first["status"] == "ACTIVE" and second["status"] == "INACTIVE"
        assert (
            first["quote"]["payment_type"] == "RENEWAL"
            and second["quote"]["payment_type"] == "NEW_SUBSCRIPTION"
        )
        assert (
            Decimal(first["quote"]["final_price"]) == 400
            and Decimal(second["quote"]["final_price"]) == 200
        )
        assert (
            datetime.fromisoformat(first["quote"]["expires_at"]).date().isoformat()
            == "2028-12-24"
        )
        assert (
            datetime.fromisoformat(second["quote"]["expires_at"]).date().isoformat()
            == "2027-12-24"
        )
        data = {
            "idempotency_key": str(uuid4()),
            "method": "CASH",
            "paid_at": "2026-12-24",
            "total": quote["total"],
            "branches": [
                {
                    **item,
                    "amount": by_branch[item["branch_id"]]["quote"]["final_price"],
                    "quote": by_branch[item["branch_id"]]["quote"]["quote"],
                    "quoted_at": by_branch[item["branch_id"]]["quote"]["quoted_at"],
                }
                for item in payload["branches"]
            ],
        }
        assert (
            await client.post(endpoint, json={**data, "total": "599.99"})
        ).status_code == 422
        write = service.record_purchase
        calls = 0

        async def reject_second(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise SubscriptionRule(
                    "SYNTHETIC_FAILURE", "Disposable persistence failure."
                )
            return await write(*args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(service, "record_purchase", reject_second)
            assert (await client.post(endpoint, json=data)).status_code == 409
        assert calls == 2
        async with factory() as db:
            assert await db.scalar(select(func.count()).select_from(Payment)) == 1
            assert await db.scalar(select(func.count()).select_from(Subscription)) == 1
        results = await asyncio.gather(
            *(client.post(endpoint, json=data) for _ in range(2))
        )
        assert [item.status_code for item in results] == [201, 201], [
            item.text for item in results
        ]
        result = results[0].json()
        assert result == results[1].json()
        assert (
            result["id"] == data["idempotency_key"] and Decimal(result["total"]) == 600
        )
        assert {item["payment"]["branch_id"] for item in result["allocations"]} == set(
            by_branch
        )
        assert all(
            item["payment"]["batch_id"] == result["id"]
            for item in result["allocations"]
        )
        assert (
            await outsider.get(
                MY + "/payments/" + result["allocations"][0]["payment"]["id"]
            )
        ).status_code == 404
        assert (
            await outsider.get(MY + "/periods/" + str(current.id))
        ).status_code == 404
        assert (
            await outsider.get(
                MY + "/payments", params={"merchant_id": str(merchant.id)}
            )
        ).status_code == 404
        next_year = datetime(2027, 12, 25, 10, tzinfo=timezone.utc)
        async with factory() as db:
            assert (
                await db.scalar(
                    coverage_query(merchant.id, branches[0].id, instant=next_year)
                )
                is not None
            )
            assert (
                await db.scalar(
                    coverage_query(merchant.id, branches[1].id, instant=next_year)
                )
                is None
            )
            instant = clock + timedelta(minutes=1)
            report = await dashboard.finance(
                db, resolve(DashboardFilters(preset=Preset.TODAY), instant)
            )
            assert (
                report.revenue.current == Decimal("950") and report.payment_count == 2
            )
            assert report.average_payment == Decimal("475") and report.by_plan[
                "ANNUAL"
            ] == Decimal("950")
            group = next(row for row in report.recent if row.batch)
            assert str(group.id) == result["id"] and group.amount == Decimal("600")
            coverage = await dashboard.coverage(
                db, datetime(2027, 12, 22, 10, tzinfo=timezone.utc)
            )
            assert coverage.upcoming[3] == 1
            assert [
                item.branch_id
                for item in coverage.attention
                if item.merchant_id == merchant.id
            ] == [branches[1].id]
        assert (await client.post(endpoint, json={**data, "notes": "changed"})).json()[
            "code"
        ] == "IDEMPOTENCY_KEY_REUSED"
        assert (
            await client.post(endpoint, json={**data, "idempotency_key": str(uuid4())})
        ).status_code == 409
        workspace = await client.get(root + "/workspace")
        assert (
            workspace.status_code == 200
            and workspace.json()["business_date"] == "2026-12-24"
        )
        period = await client.get(f"{root}/periods/{current.id}")
        assert period.status_code == 200
        assert {branch["id"] for branch in period.json()["covered_branches"]} == {
            str(branches[0].id)
        }
        summary = await client.get(
            ADMIN + "/payments/summary", params={"batch_id": result["id"]}
        )
        assert (
            summary.json()["count"] == 1 and Decimal(summary.json()["total"]) == 600
        ), summary.text
        branch_rows = await client.get(
            ADMIN + "/branches",
            params={"merchant_id": str(merchant.id), "sort_by": "branch_name"},
        )
        assert branch_rows.status_code == 200 and branch_rows.json()["total"] == 2, (
            branch_rows.text
        )
        branch_totals = await client.get(
            ADMIN + "/payments/summary",
            params={"batch_id": result["id"], "branch_id": str(branches[1].id)},
        )
        assert (
            branch_totals.json()["count"] == 1
            and Decimal(branch_totals.json()["total"]) == 200
        ), branch_totals.text
        group = f"{ADMIN}/batches/{result['id']}"
        missing = f"{ADMIN}/batches/{uuid4()}"
        assert (await member.get(group)).status_code == 403
        assert (await client.get(missing)).status_code == 404
        assert (await client.get(f"{missing}/receipt")).status_code == 404
        assert (await client.get(group)).json() == result
        assert (await member.get(f"{group}/receipt")).status_code == 403
        receipt = await client.get(f"{group}/receipt")
        assert receipt.status_code == 200 and receipt.content.startswith(b"%PDF"), (
            receipt.text[:200]
        )

        def failed_renderer(*_args):
            raise OSError("Synthetic renderer failure")

        monkeypatch.setattr(route, "render_batch_receipt", failed_renderer)
        unavailable = await client.get(f"{group}/receipt")
        assert (
            unavailable.status_code == 503
            and unavailable.json()["code"] == "RECEIPT_UNAVAILABLE"
        )
        assert "Synthetic renderer failure" not in unavailable.text
        assert (await client.get(group)).json() == result


async def test_exact_expiration_owner_read_only_staff_and_marketing_guards(
    browser, factory, make_tenant, make_user, login
):
    tenant = await make_tenant("Expiring fixture")
    merchant, branches = tenant
    owner = await make_user(
        "expired-billing-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    employee = await make_user("expired-billing-clerk", tenant=tenant)
    admin = await make_user("expired-billing-admin", role=RoleName.SUPER_ADMIN)
    branch = branches[0]
    async with (
        browser() as staff,
        browser() as member,
        browser() as client,
        browser() as public,
    ):
        for connection, account in (
            (staff, employee),
            (member, owner),
            (client, admin),
        ):
            assert (await login(connection, account.username)).status_code == 200
        async with factory.begin() as db:
            previous = await db.scalar(
                select(Subscription).where(Subscription.merchant_id == merchant.id)
            )
            expires = await db.scalar(select(func.clock_timestamp()))
            previous.expires_at = expires
            campaign_id = uuid4()
            db.add(
                Campaign(
                    id=campaign_id,
                    merchant_id=merchant.id,
                    created_by_user_id=owner.id,
                    title="Fixture",
                    message="Fixture",
                    target_type=TargetType.ALL_CUSTOMERS,
                    status=CampaignStatus.SCHEDULED,
                    execution_key=uuid4(),
                    updated_at=expires - timedelta(milliseconds=1),
                )
            )
        async with factory.begin() as db:
            assert (
                await db.scalar(coverage_query(merchant.id, branch.id, instant=expires))
                is None
            )
            assert (
                await db.scalar(
                    coverage_query(
                        merchant.id,
                        branch.id,
                        instant=expires - timedelta(microseconds=1),
                    )
                )
                == previous.id
            )
        assert (await staff.get("/api/v1/auth/me")).json()["detail"][
            "code"
        ] == "SUBSCRIPTION_EXPIRED"
        assert (await staff.post("/api/v1/auth/refresh")).status_code == 403
        assert (await login(staff, employee.username)).status_code == 403
        assert (await member.get(MY)).json()["status"] == "EXPIRED"
        for path in (
            "/api/v1/my/merchant",
            "/api/v1/my/customers",
            "/api/v1/my/loyalty/transactions",
        ):
            assert (await member.get(path)).status_code == 200
        for path, payload in (
            (
                "/api/v1/my/merchant",
                {"description_ar": "وصف تجريبي", "description_en": "Blocked"},
            ),
            (f"/api/v1/my/branches/{branch.id}", {"proximity_enabled": False}),
        ):
            blocked = await member.patch(path, json=payload)
            assert (
                blocked.status_code == 403
                and blocked.json()["detail"]["code"] == "SUBSCRIPTION_EXPIRED"
            )
        assert (
            await member.post(
                "/api/v1/my/marketing/campaigns",
                json={
                    "title_ar": "عرض تجريبي",
                    "title_en": "Offer",
                    "message_ar": "رسالة تجريبية",
                    "message_en": "Test",
                    "target_type": "ALL_CUSTOMERS",
                },
            )
        ).status_code == 403
        enroll = f"/api/v1/public/customers/enroll/{branch.registration_code}"
        assert (await public.get(enroll)).status_code == 403
        assert (
            await public.post(
                enroll,
                json={
                    "full_name": "Customer",
                    "date_of_birth": "1990-02-28",
                    "phone": "+12025550151",
                },
            )
        ).status_code == 403
        endpoint = service_path(merchant) + "/purchase"
        body = purchase_body(branches[:1])
        quote = await preview(client, endpoint, body)
        response = await client.post(endpoint, json=confirm_body(body, quote))
        assert response.status_code == 201, response.text
        assert (
            datetime.fromisoformat(response.json()["subscription"]["starts_at"])
            >= expires
        )
        assert (await member.get(MY)).json()["status"] == "ACTIVE"
        assert (await login(staff, employee.username)).status_code == 200
        async with factory.begin() as db:
            assert await start_due(db)
        async with factory() as db:
            campaign = await db.get(Campaign, campaign_id)
            assert (
                campaign.status == CampaignStatus.FAILED
                and campaign.last_error == "SUBSCRIPTION_COVERAGE_ENDED"
            )


async def test_expiration_worker_claims_once_and_schedules_large_wallet_update(
    factory, make_tenant
):
    merchant, branches = await make_tenant("Wallet subscription scale")
    async with factory.begin() as db:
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
            INSERT INTO apple_wallet_passes (id, merchant_id, customer_id, serial_number, authentication_token)
            SELECT gen_random_uuid(), merchant_id, id, replace(id::text,'-',''), 'synthetic' FROM customers
        """)
        )
        await db.execute(
            update(Subscription)
            .where(Subscription.merchant_id == merchant.id)
            .values(expires_at=func.clock_timestamp())
        )
    executed = []
    engine = factory.kw["bind"].sync_engine

    def capture(conn, cursor, statement, parameters, context, executemany):
        executed.append(statement)

    async def claim():
        async with factory.begin() as db:
            return await process_expirations(db)

    event.listen(engine, "before_cursor_execute", capture)
    started = perf_counter()
    try:
        counts = await asyncio.gather(claim(), claim())
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert sorted(counts) == [0, 1] and len(executed) == 5
    print(
        f"Two expiration workers and 1200 passes: {len(executed)} statements, {(perf_counter() - started) * 1000:.2f} ms"
    )
    async with factory.begin() as db:
        assert await process_expirations(db) == 0
        assert await db.scalar(text("SELECT count(*) FROM wallet_update_jobs")) == 1200
        assert await db.scalar(text("SELECT count(*) FROM apple_wallet_passes")) == 1200


async def test_month_end_leap_day_and_local_trial_clock():
    start = datetime(2027, 8, 31, 10, tzinfo=BUSINESS_ZONE)
    ends = calendar_end(start, Plan.SEMI_ANNUAL).astimezone(BUSINESS_ZONE)
    assert (ends.year, ends.month, ends.day, ends.hour) == (2028, 2, 29, 10)
    next_year = calendar_end(ends, Plan.ANNUAL).astimezone(BUSINESS_ZONE)
    assert (next_year.year, next_year.month, next_year.day, next_year.hour) == (
        2029,
        2,
        28,
        10,
    )
    local = datetime(2026, 10, 20, 10, tzinfo=BUSINESS_ZONE)
    after = trial_end(local, 14).astimezone(BUSINESS_ZONE)
    assert after.hour == local.hour and after.utcoffset() != local.utcoffset()


async def test_paid_merchant_creation_payment_failure_rolls_back_everything(
    browser, factory, make_user, login
):
    admin = await make_user("billing-onboard", role=RoleName.SUPER_ADMIN)
    merchant = {
        "name_ar": "اسم تجريبي",
        "name_en": "Paid Fixture",
        "slug": "paid-fixture",
        "business_type_ar": "تجارة التجزئة",
        "business_type_en": "Retail",
        "owner": {
            "username": "paid-fixture-owner",
            "full_name": "Owner Fixture",
            "email": "owner@example.com",
            "password": "synthetic fixture password",
        },
        "first_branch": {
            "name_ar": "اسم تجريبي",
            "name_en": "Main",
            "address_ar": "شارع الاختبار",
            "address_en": "100 Fixture Street",
        },
    }
    async with browser() as client:
        assert (await login(client, admin.username)).status_code == 200
        plan = {"subscription_type": "SEMI_ANNUAL", "agreed_price": "200.00"}
        quote = (await client.post(ADMIN + "/price-preview", json=plan)).json()
        incomplete = {
            **merchant,
            "subscription": {
                "kind": "PAID",
                **confirm_body(plan, quote, amount="199.00"),
            },
        }
        rejected = await client.post("/api/v1/merchants", json=incomplete)
        assert (
            rejected.status_code == 422
            and rejected.json()["detail"]["code"] == "PAYMENT_AMOUNT_MISMATCH"
        ), rejected.text
        async with factory() as db:
            assert await db.scalar(select(func.count()).select_from(Merchant)) == 0
            assert await db.scalar(select(func.count()).select_from(Branch)) == 0
            assert await db.scalar(select(func.count()).select_from(Payment)) == 0
        request = {
            **merchant,
            "subscription": {
                "kind": "PAID",
                **confirm_body(plan, quote, method="BANK_TRANSFER"),
            },
        }
        response = await client.post("/api/v1/merchants", json=request)
        assert response.status_code == 201, response.text
        activated = response.json()
        assert (
            activated["subscription"]["branch_count"] == 1
            and activated["payment"]["amount"] == "200.00"
        )
        assert (
            activated["first_branch"]["merchant_id"]
            == activated["subscription"]["merchant_id"]
            == activated["id"]
        )


async def test_subscription_reporting_performance(
    browser, factory, make_tenant, make_user, login
):
    tenant = await make_tenant("Measured owner")
    merchant, branches = tenant
    admin = await make_user("billing-performance", role=RoleName.SUPER_ADMIN)
    owner = await make_user(
        "billing-performance-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    async with factory.begin() as db:
        for statement in (
            """INSERT INTO merchants (id,name,slug,business_type)
               SELECT gen_random_uuid(), 'Bench '||n, 't10-bench-'||n, 'Retail' FROM generate_series(1,300) n""",
            """INSERT INTO branches (id,merchant_id,name,address)
               SELECT gen_random_uuid(), id, 'Main', 'Performance' FROM merchants WHERE slug LIKE 't10-bench-%'""",
            """INSERT INTO subscriptions (id,merchant_id,subscription_type,starts_at,expires_at,branch_count,original_price,
                                          final_price,pricing_snapshot,created_by)
               SELECT gen_random_uuid(),id,'ANNUAL',statement_timestamp()-interval '12 months'+interval '7 days',
                      statement_timestamp()+interval '7 days',1,400,380,'{"currency":"USD"}',:admin
               FROM merchants WHERE slug LIKE 't10-bench-%'""",
            """INSERT INTO subscription_branches (merchant_id,subscription_id,branch_id)
               SELECT s.merchant_id,s.id,b.id FROM subscriptions s JOIN branches b ON b.merchant_id=s.merchant_id
               JOIN merchants m ON m.id=s.merchant_id WHERE m.slug LIKE 't10-bench-%'""",
            """INSERT INTO subscription_payments (id,merchant_id,subscription_id,payment_type,payment_method,original_amount,amount,
                                                  paid_at,recorded_by,idempotency_key,request_fingerprint,pricing_snapshot)
               SELECT gen_random_uuid(),s.merchant_id,s.id,'NEW_SUBSCRIPTION','CASH',400,380,s.starts_at,:admin,
                      gen_random_uuid(),repeat('f',64),'{"currency":"USD"}' FROM subscriptions s
               JOIN merchants m ON m.id=s.merchant_id WHERE m.slug LIKE 't10-bench-%'""",
        ):
            await db.execute(text(statement), {"admin": admin.id})
    executed = []
    engine = factory.kw["bind"].sync_engine

    def capture(conn, cursor, statement, parameters, context, executemany):
        executed.append(statement)

    async def measure(label, call):
        executed.clear()
        started = perf_counter()
        response = await call
        elapsed = (perf_counter() - started) * 1000
        assert response.status_code in (200, 201), response.text
        print(
            f"Subscription benchmark {label}: {len(executed)} SQL statements, {elapsed:.2f} ms"
        )
        return response.json()

    async with browser() as platform, browser() as staff:
        assert (await login(platform, admin.username)).status_code == 200
        assert (await login(staff, owner.username)).status_code == 200
        event.listen(engine, "before_cursor_execute", capture)
        try:
            detail = await measure("owner detail", staff.get(MY))
            assert detail["merchant_id"] == str(merchant.id)
            received = await measure(
                "authorized customer creation",
                staff.post(
                    "/api/v1/my/customers",
                    json={
                        "full_name": "Fixture",
                        "date_of_birth": "1990-02-28",
                        "phone": "+12025550147",
                        "registration_branch_id": str(branches[0].id),
                    },
                ),
            )
            assert received["merchant_id"] == str(merchant.id)
            print(
                f"Customer creation subscription checks: {sum('FROM subscriptions' in sql for sql in executed)}"
            )
            history = await measure(
                "300 periods filtered page 25",
                platform.get(
                    ADMIN + "/periods",
                    params={
                        "search": "Bench",
                        "subscription_type": "ANNUAL",
                        "page": 2,
                        "page_size": 25,
                    },
                ),
            )
            assert history["total"] == 300 and len(history["items"]) == 25
            due = await measure(
                "300 upcoming merchants",
                platform.get(
                    ADMIN + "/merchants",
                    params={
                        "status": "ACTIVE",
                        "remaining_days_max": 14,
                        "page_size": 25,
                    },
                ),
            )
            assert due["total"] == 300 and len(due["items"]) == 25
            payments = await measure(
                "300 payments filtered page 25",
                platform.get(
                    ADMIN + "/payments",
                    params={
                        "payment_method": "CASH",
                        "search": "Bench",
                        "page_size": 25,
                    },
                ),
            )
            assert payments["total"] == 300 and len(payments["items"]) == 25
            analytics = await measure(
                "300 payment and 301 merchant analytics",
                platform.get(ADMIN + "/analytics"),
            )
            assert (
                Decimal(analytics["revenue"]) == 114000
                and analytics["statuses"]["ACTIVE"] == 300
            )
        finally:
            event.remove(engine, "before_cursor_execute", capture)


async def test_database_rejects_overlapping_and_unpaid_periods_and_late_renewal_starts_now(
    browser,
    factory,
    make_tenant,
    make_user,
    login,
):
    merchant, branches = await make_tenant(
        "Previously expired paid coverage", subscribed=False
    )
    admin = await make_user("late-billing-admin", role=RoleName.SUPER_ADMIN)
    start = datetime.now(timezone.utc) - timedelta(days=400)
    async with factory.begin() as db:
        previous = await paid_period(db, merchant, admin, branches[:1], start)
    with pytest.raises(IntegrityError) as overlap:
        async with factory.begin() as db:
            await paid_period(
                db, merchant, admin, branches[:1], start + timedelta(days=3)
            )
    assert "ex_subscription_branches_period" in str(overlap.value)
    with pytest.raises(IntegrityError, match="matching confirmed payment"):
        async with factory.begin() as db:
            until = calendar_end(previous.expires_at, Plan.ANNUAL)
            period = Subscription(
                merchant_id=merchant.id,
                subscription_type=Plan.ANNUAL,
                starts_at=previous.expires_at,
                expires_at=until,
                branch_count=1,
                original_price=400,
                final_price=400,
                pricing_snapshot={"currency": "USD"},
                created_by=admin.id,
            )
            db.add(period)
            await db.flush()
            db.add(
                CoveredBranch(
                    merchant_id=merchant.id,
                    subscription_id=period.id,
                    branch_id=branches[0].id,
                )
            )
    async with browser() as client:
        assert (await login(client, admin.username)).status_code == 200
        root = service_path(merchant)
        assert (await client.get(root)).json()["status"] == "EXPIRED"
        body = purchase_body(branches[:1], plan="SEMI_ANNUAL", kind="RENEWAL")
        quote = await preview(client, root + "/purchase", body)
        before = datetime.now(timezone.utc)
        response = await client.post(root + "/purchase", json=confirm_body(body, quote))
        assert response.status_code == 201, response.text
        new = response.json()["subscription"]
        assert (
            before
            <= datetime.fromisoformat(new["starts_at"])
            <= datetime.now(timezone.utc)
        )
        assert (await client.get(root)).json()["status"] == "ACTIVE"
        async with factory.begin() as db:
            await paid_period(
                db, merchant, admin, branches[1:], before + timedelta(days=5)
            )
        batch_quote = await preview(
            client,
            root + "/purchase/batch",
            {
                "branches": [
                    {"branch_id": str(branch.id), "subscription_type": "ANNUAL"}
                    for branch in branches
                ],
            },
        )
        assert batch_quote["total"] is None
        lines = {line["branch"]["id"]: line for line in batch_quote["branches"]}
        assert lines[str(branches[0].id)]["quote"]["payment_type"] == "RENEWAL"
        assert lines[str(branches[1].id)]["issue"] == "PREPAID_COVERAGE_CONFLICT"
        assert lines[str(branches[1].id)]["quote"] is None

import asyncio
import re
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import update

from app.core.business_time import BUSINESS_ZONE
from app.features.authorization.registry import RoleName
from app.features.merchants.model import Merchant

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
ROOT = "/api/v1/subscriptions"


async def test_trial_preview_scoped_coverage_and_optimistic_extension(
    browser, make_user, make_tenant, login
):
    tenant = await make_tenant("Trial workspace", subscribed=False)
    merchant, branches = tenant
    _, outside_branches = await make_tenant(subscribed=False)
    admin = await make_user("trial-workspace-admin", role=RoleName.SUPER_ADMIN)
    owner = await make_user(
        "trial-workspace-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    base = f"/api/v1/merchants/{merchant.id}"
    path = f"{base}/subscription"
    async with browser() as platform, browser() as member:
        assert (await login(platform, admin.username)).is_success
        assert (await login(member, owner.username)).is_success
        assert (await member.get(f"{path}/workspace")).status_code == 403
        branch_path = f"{path}/branches/{branches[0].id}"
        initial = (await platform.get(branch_path)).json()
        assert (
            initial["trial_allowed"] and initial["purchase_type"] == "NEW_SUBSCRIPTION"
        )
        assert (
            await platform.post(
                f"{path}/trial/preview",
                json={
                    "branch_ids": [str(outside_branches[0].id)],
                },
            )
        ).status_code == 404
        select = {"days": 12, "branch_ids": [str(branches[0].id)]}
        quoted = (await platform.post(f"{path}/trial/preview", json=select)).json()
        assert quoted["branch_count"] == 1 and Decimal(quoted["cost"]) == 0
        trial = (await platform.post(f"{path}/trial", json=select)).json()
        assert trial["subscription_type"] == "TRIAL"
        assert (await platform.post(f"{path}/trial", json=select)).status_code == 409
        new_branch = await platform.post(
            f"{base}/branches",
            params={"cover_trial": False},
            json={
                "name_en": "Uncovered",
                "name_ar": "فرع جديد",
                "address_en": "Market Street",
                "address_ar": "شارع السوق",
            },
        )
        assert new_branch.status_code == 201, new_branch.text
        result = await platform.get(
            f"{path}/branches", params={"period_id": trial["id"], "covered": False}
        )
        assert {row["id"] for row in result.json()["items"]} == {
            str(branches[1].id),
            new_branch.json()["id"],
        }
        second_select = {"days": 4, "branch_ids": [str(branches[1].id)]}
        second = await platform.post(f"{path}/trial", json=second_select)
        assert second.status_code == 201, second.text
        assert second.json()["id"] != trial["id"]
        estimated = (
            await platform.post(
                f"{path}/trial/extension/preview",
                json={"days": 2, "branch_id": str(branches[0].id)},
            )
        ).json()
        assert estimated["current_expiration"] == trial["expires_at"]
        payload = {
            "days": 2,
            "branch_id": str(branches[0].id),
            "expected_expires_at": estimated["current_expiration"],
        }
        responses = await asyncio.gather(
            *(platform.post(f"{path}/trial/extension", json=payload) for _ in range(2))
        )
        assert sorted(item.status_code for item in responses) == [200, 409]
        assert (await platform.get(branch_path)).json()["period"][
            "expires_at"
        ] == estimated["expires_at"]
        assert (await platform.get(f"{path}/branches/{branches[1].id}")).json()[
            "period"
        ]["expires_at"] == second.json()["expires_at"]
        summary = await platform.get(
            f"{ROOT}/branches/summary", params={"merchant_id": str(merchant.id)}
        )
        assert (
            summary.status_code == 200
            and summary.json()["trial"] == 2
            and summary.json()["inactive"] == 1
        ), summary.text
        assert (await platform.get(f"{ROOT}/payments/summary")).json()["count"] == 0


async def test_filtered_payment_totals_stable_receipt_and_calendar_payment_date(
    browser,
    factory,
    make_tenant,
    make_user,
    login,
    monkeypatch,
):
    tenant = await make_tenant("Historical Store", subscribed=False)
    merchant, branches = tenant
    admin = await make_user("receipt-super-admin", role=RoleName.SUPER_ADMIN)
    owner = await make_user(
        "receipt-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    purchase = f"/api/v1/merchants/{merchant.id}/subscription/purchase"
    today = datetime.now(BUSINESS_ZONE).date()
    paid_date = today - timedelta(days=2)
    async with browser() as client, browser() as member:
        assert (await login(client, admin.username)).is_success
        assert (await login(member, owner.username)).is_success
        settings = (await client.get(f"{ROOT}/settings")).json()
        patch = {
            "expected_updated_at": settings["updated_at"],
            "annual_base_price": "420.00",
        }
        assert (await client.patch(f"{ROOT}/settings", json=patch)).status_code == 200
        stale = await client.patch(f"{ROOT}/settings", json=patch)
        assert (
            stale.status_code == 409
            and stale.json()["code"] == "STALE_SUBSCRIPTION_SETTINGS"
        )

        async def pay(kind, method, when, price):
            raw = {
                "branch_ids": [str(branches[0].id)],
                "subscription_type": "ANNUAL",
                "payment_type": kind,
                "agreed_price": price,
            }
            response = await client.post(f"{purchase}/preview", json=raw)
            assert response.status_code == 200, response.text
            quote = response.json()
            return await client.post(
                purchase,
                json={
                    **raw,
                    "payment": {
                        "idempotency_key": str(uuid4()),
                        "quote": quote["quote"],
                        "quoted_at": quote["quoted_at"],
                        "method": method,
                        "amount": quote["final_price"],
                        "paid_at": when,
                        "notes": "دفعة اختبار · Test payment",
                    },
                },
            )

        future = await pay(
            "NEW_SUBSCRIPTION", "CASH", (today + timedelta(days=1)).isoformat(), "400"
        )
        assert (
            future.status_code == 422
            and future.json()["code"] == "PAYMENT_DATE_IN_FUTURE"
        )
        naive = await pay("NEW_SUBSCRIPTION", "CASH", f"{paid_date}T00:00:00", "400")
        assert naive.status_code == 422
        saved = await pay("NEW_SUBSCRIPTION", "CASH", paid_date.isoformat(), "400")
        assert saved.status_code == 201, saved.text
        initial = saved.json()
        payment = initial["payment"]
        assert (
            "receipt"
            not in (
                await member.get(f"/api/v1/my/subscription/payments/{payment['id']}")
            ).json()["pricing_snapshot"]
        )
        assert (
            datetime.fromisoformat(payment["paid_at"]).astimezone(BUSINESS_ZONE).date()
            == paid_date
        )
        assert (
            datetime.fromisoformat(initial["subscription"]["starts_at"])
            .astimezone(BUSINESS_ZONE)
            .date()
            == today
        )
        renewal = await pay("RENEWAL", "BANK_TRANSFER", today.isoformat(), "425")
        assert renewal.status_code == 201, renewal.text

        page = (await client.get(f"{ROOT}/payments", params={"page_size": 1})).json()
        assert page["total"] == 2 and len(page["items"]) == 1
        summary = (
            await client.get(f"{ROOT}/payments/summary", params={"page_size": 1})
        ).json()
        assert summary == {
            "total": "825.00",
            "count": 2,
            "cash": "400.00",
            "bank_transfer": "425.00",
        }
        filtered = (
            await client.get(
                f"{ROOT}/payments/summary",
                params={
                    "merchant_id": str(merchant.id),
                    "payment_method": "CASH",
                    "date_from": paid_date.isoformat(),
                    "date_to": paid_date.isoformat(),
                    "search": payment["id"],
                },
            )
        ).json()
        assert filtered["count"] == 1 and Decimal(filtered["total"]) == 400
        statuses = (await client.get(f"{ROOT}/summary")).json()
        assert statuses["active"] == 1 and statuses["upcoming"]["30"] == 0
        listing = (
            await client.get(
                f"{ROOT}/merchants", params={"subscription_type": "ANNUAL"}
            )
        ).json()
        assert listing["items"][0]["original_price"] == "420.00"

        receipt_path = f"{ROOT}/payments/{payment['id']}/receipt"
        assert (await member.get(receipt_path)).status_code == 403
        assert (
            await client.get(f"{ROOT}/payments/{uuid4()}/receipt")
        ).status_code == 404
        receipt = await client.get(receipt_path)
        assert receipt.status_code == 200, receipt.text
        assert receipt.headers["content-type"] == "application/pdf"
        assert "no-store" in receipt.headers["cache-control"]
        assert f"ETA-{payment['id']}.pdf" in receipt.headers["content-disposition"]
        assert receipt.content.startswith(b"%PDF") and re.search(
            rb"/MediaBox\s*\[\s*0\s+0\s+595", receipt.content
        )

        def fail_once(*args):
            raise OSError("synthetic renderer failure")

        with monkeypatch.context() as patch:
            patch.setattr("app.features.subscriptions.route.render_receipt", fail_once)
            assert (await client.get(receipt_path)).json()[
                "code"
            ] == "RECEIPT_UNAVAILABLE"
        assert (await client.get(f"{ROOT}/payments/summary")).json()["count"] == 2

        assert (
            await client.patch(f"{ROOT}/settings", json={"annual_base_price": "550.00"})
        ).is_success
        async with factory.begin() as db:
            await db.execute(
                update(Merchant)
                .where(Merchant.id == merchant.id)
                .values(name="Renamed Store")
            )
        again = await client.get(receipt_path)
        assert (
            again.headers["content-disposition"]
            == receipt.headers["content-disposition"]
        )
        pattern = re.compile(rb"\xff\xd8.*?\xff\xd9", re.S)
        assert (
            pattern.search(again.content).group()
            == pattern.search(receipt.content).group()
        )

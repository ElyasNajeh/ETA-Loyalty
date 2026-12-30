import asyncio
from contextlib import AsyncExitStack
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
from random import Random
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from PIL import Image
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.core.request_limits import MAX_IMAGE_BYTES
from app.features.audit.model import AuditLog
from app.features.authorization.registry import (
    CUSTOMERS_VIEW,
    LOYALTY_EARN,
    LOYALTY_REVERSE,
    LOYALTY_TRANSACTIONS_VIEW,
    REWARDS_REDEEM,
    REWARDS_VIEW,
    RoleName,
)
from app.features.branches.model import Branch
from app.features.customers.model import Customer
from app.features.loyalty import service as ledger
from app.features.loyalty.model import (
    CustomerBranchBalance,
    LoyaltyTransaction,
    LoyaltyTransactionAllocation,
)
from app.features.rewards import redemption
from app.features.rewards import service as catalog
from app.features.subscriptions.model import Subscription
from app.shared.fields import MAX_BALANCE
from app.shared.images import image_path

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
REWARDS = "/api/v1/my/rewards"
LOOKUP = f"{REWARDS}/customer-lookup"
PREVIEW = f"{REWARDS}/redemptions/preview"
CONFIRM = f"{REWARDS}/redemptions"
LOYALTY = "/api/v1/my/loyalty"
SETTINGS = f"{LOYALTY}/settings"
TRANSACTIONS = f"{LOYALTY}/transactions"
CUSTOMERS = "/api/v1/my/customers"
GRANTS = [
    CUSTOMERS_VIEW,
    LOYALTY_EARN,
    LOYALTY_REVERSE,
    LOYALTY_TRANSACTIONS_VIEW,
    REWARDS_REDEEM,
    REWARDS_VIEW,
]


@pytest_asyncio.fixture
async def shop(browser, factory, make_tenant, make_user, login, cover_trial_branches):
    tenant = await make_tenant("Rewards Shop")
    merchant, branches = tenant
    third = Branch(merchant_id=merchant.id, name="Third", address="3 Fixture Street")
    async with factory.begin() as db:
        db.add(third)
        await db.flush()
        await cover_trial_branches(db, merchant.id, [third])
    owner = await make_user(
        "rewards-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    clerk = await make_user("rewards-clerk", tenant=tenant)
    second = await make_user("second-clerk", tenant=tenant, branch_index=1)
    admin = await make_user("rewards-platform", role=RoleName.SUPER_ADMIN)
    async with AsyncExitStack() as stack:
        clients = [await stack.enter_async_context(browser()) for _ in range(4)]
        for client, account in zip(clients, (owner, clerk, second, admin), strict=True):
            assert (await login(client, account.username)).status_code == 200
        for account in (clerk, second):
            response = await clients[0].put(
                f"/api/v1/my/employees/{account.id}/permissions",
                json={"permissions": GRANTS},
            )
            assert response.status_code == 200, response.text
        customer = await register(clients[0], str(branches[1].id))
        yield SimpleNamespace(
            merchant=merchant.id,
            branch=str(branches[0].id),
            other=str(branches[1].id),
            third=str(third.id),
            owner=clients[0],
            clerk=clients[1],
            second=clients[2],
            admin=clients[3],
            clerk_id=clerk.id,
            admin_id=admin.id,
            customer=customer,
        )


async def register(client, branch, phone="+12025550143"):
    response = await client.post(
        CUSTOMERS,
        json={
            "full_name": "Redemption Customer",
            "date_of_birth": "1990-02-28",
            "phone": phone,
            "registration_branch_id": branch,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def test_subscription_expiry_while_earning_waits_for_customer_lock(
    shop, factory, monkeypatch
):
    recorded = await earn(shop.owner, shop.customer, 10, branch=shop.branch)
    reward = await make_reward(shop.owner)
    _, planned = await prepare(shop.owner, shop.customer, reward, branch=shop.branch)
    next_earn = await prepare_earning(shop.owner, shop.customer, 10, branch=shop.branch)
    boundary = datetime.now(timezone.utc) + timedelta(seconds=1.5)
    async with factory.begin() as db:
        period = await db.scalar(
            select(Subscription).where(Subscription.merchant_id == shop.merchant)
        )
        period.expires_at = boundary
    attempting_customer_lock = asyncio.Event()
    original = ledger.scoped_customer

    async def instrument(*args, **kwargs):
        if kwargs.get("lock"):
            attempting_customer_lock.set()
        return await original(*args, **kwargs)

    monkeypatch.setattr(ledger, "scoped_customer", instrument)
    async with asyncio.TaskGroup() as tasks:
        async with factory.begin() as db:
            await db.scalar(
                select(Customer.id)
                .where(Customer.id == UUID(shop.customer))
                .with_for_update()
            )
            pending = tasks.create_task(shop.owner.post(TRANSACTIONS, json=next_earn))
            await asyncio.wait_for(attempting_customer_lock.wait(), timeout=3)
            await asyncio.sleep(
                max(0, (boundary - datetime.now(timezone.utc)).total_seconds()) + 0.05
            )
    assert pending.result().status_code == 403
    assert pending.result().json()["detail"]["code"] == "SUBSCRIPTION_EXPIRED"
    rejected = await shop.owner.post(CONFIRM, json=planned)
    assert (
        rejected.status_code == 403
        and rejected.json()["detail"]["code"] == "SUBSCRIPTION_EXPIRED"
    )
    reversal = await shop.owner.post(
        reverse_path(recorded),
        json={
            "branch_id": shop.branch,
            "reason": "Expired subscription fixture",
            "idempotency_key": str(uuid4()),
        },
    )
    assert (
        reversal.status_code == 403
        and reversal.json()["detail"]["code"] == "SUBSCRIPTION_EXPIRED"
    )
    assert (await shop.owner.delete(f"{REWARDS}/{reward['id']}")).status_code == 403
    async with factory() as db:
        assert (
            await db.scalar(select(func.count()).select_from(LoyaltyTransaction)) == 1
        )


async def make_reward(client, points=5, **kwargs):
    response = await client.post(
        REWARDS,
        json={
            "name_ar": "اسم تجريبي",
            "name_en": "Fixture Reward",
            "points_required": points,
            "reward_type": "FREE_ITEM",
            **kwargs,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def prepare_earning(client, customer, points, branch=None):
    data = {"customer_id": customer, "purchase_amount": str(points * 10)}
    if branch:
        data["branch_id"] = branch
    result = await client.post(f"{LOYALTY}/earn/preview", json=data)
    assert result.status_code == 200, result.text
    preview = result.json()
    return {
        **data,
        "settings_version": preview["settings_version"],
        "expected_balance_before": preview["balance_before"],
        "idempotency_key": str(uuid4()),
    }


async def earn(client, customer, points, branch=None):
    result = await client.post(
        TRANSACTIONS, json=await prepare_earning(client, customer, points, branch)
    )
    assert result.status_code == 201, result.text
    return result.json()


async def prepare(client, customer, reward, *, branch=None, voucher_amount=None):
    data = {"customer_id": customer, "reward_id": reward["id"]}
    if voucher_amount is not None:
        data["voucher_amount"] = voucher_amount
    if branch is not None:
        data["branch_id"] = branch
    response = await client.post(PREVIEW, json=data)
    assert response.status_code == 200, response.text
    preview = response.json()
    return preview, {
        **data,
        **{
            field: preview[field]
            for field in ("settings_version", "reward_revision", "balance_revision")
        },
        "idempotency_key": str(uuid4()),
    }


def allocations(transaction):
    return {
        entry["branch_id"]: entry["points_delta"]
        for entry in transaction["allocations"]
    }


def reverse_path(transaction):
    return f"{TRANSACTIONS}/{transaction['id']}/reversals"


@pytest.mark.parametrize(
    ("kind", "amount", "currency"),
    [
        ("FREE_ITEM", None, None),
        ("VOUCHER", "23.1255", "ILS"),
        ("PERCENTAGE_DISCOUNT", "100", None),
        ("FIXED_DISCOUNT", "0.0001", "ILS"),
        ("CUSTOM", None, None),
    ],
)
async def test_types_currency_and_edit_validation(shop, kind, amount, currency):
    reward = await make_reward(shop.owner, reward_type=kind, reward_value=amount)
    assert reward["reward_type"] == kind and reward["currency"] == currency
    assert (None if amount is None else Decimal(amount)) == (
        None if reward["reward_value"] is None else Decimal(reward["reward_value"])
    )
    assert (
        await shop.owner.patch(SETTINGS, json={"currency": "USD"})
    ).status_code == 200
    changed = await shop.owner.patch(
        f"{REWARDS}/{reward['id']}",
        json={
            "description_ar": "وصف تجريبي",
            "description_en": "Updated terms",
            "points_required": 9,
        },
    )
    assert (
        changed.json()["currency"] == currency
        and changed.json()["points_required"] == 9
    )
    invalid = (
        "100.0001" if kind == "PERCENTAGE_DISCOUNT" else ("0" if currency else "1")
    )
    assert (
        await shop.owner.patch(
            f"{REWARDS}/{reward['id']}", json={"reward_value": invalid}
        )
    ).status_code == 422
    if amount is not None:
        assert (
            await shop.owner.patch(
                f"{REWARDS}/{reward['id']}", json={"reward_value": None}
            )
        ).status_code == 422
    changed_kind = await shop.owner.patch(
        f"{REWARDS}/{reward['id']}",
        json={
            "reward_type": "FIXED_DISCOUNT",
            "reward_value": "7.2500",
        },
    )
    assert changed_kind.status_code == 200 and changed_kind.json()["currency"] == (
        currency or "USD"
    )
    cleared = await shop.owner.patch(
        f"{REWARDS}/{reward['id']}", json={"reward_type": "CUSTOM"}
    )
    assert (
        cleared.status_code == 200
        and cleared.json()["reward_value"] is cleared.json()["currency"] is None
    )


async def test_catalog_lifecycle_image_validation_and_storage_isolation(
    shop, browser, make_tenant, make_user, login, tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    for changes in (
        {"reward_type": "GIFT_CARD"},
        {"points_required": 0},
        {"points_required": 2**63},
        {"currency": "USD"},
        {"image_path": "unsafe.png"},
        {"reward_type": "VOUCHER"},
        {"reward_value": "NaN"},
    ):
        rejected = await shop.owner.post(
            REWARDS,
            json={
                "name_ar": "اسم تجريبي",
                "name_en": "Invalid Reward",
                "points_required": 5,
                "reward_type": "FREE_ITEM",
                **changes,
            },
        )
        assert rejected.status_code == 422
    reward = await make_reward(
        shop.owner,
        name_en="Blue Cup",
        name_ar="كوب أزرق",
        description_en="Useful description",
        description_ar="وصف مفيد",
    )
    path = f"{REWARDS}/{reward['id']}"
    image = f"{path}/image"
    assert (
        await shop.clerk.get(
            REWARDS,
            params={
                "search": "description",
                "page_size": 1,
                "sort_by": "points_required",
            },
        )
    ).json()["total"] == 1
    assert (await shop.owner.patch(path, json={"is_active": False})).json()[
        "is_active"
    ] is False
    assert (await shop.clerk.get(REWARDS, params={"is_active": True})).json()[
        "total"
    ] == 0
    assert (await shop.owner.patch(path, json={"is_active": True})).json()[
        "is_active"
    ] is True
    assert (
        await shop.owner.put(
            image, files={"file": ("wrong.png", b"invalid", "image/png")}
        )
    ).status_code == 422
    assert (
        await shop.owner.put(
            image,
            files={"file": ("huge.png", b"x" * (MAX_IMAGE_BYTES + 1), "image/png")},
        )
    ).status_code == 413
    output = BytesIO()
    Image.frombytes("RGB", (256, 256), Random(6).randbytes(256 * 256 * 3)).save(
        output, format="PNG"
    )
    png = output.getvalue()
    assert len(png) > 65536
    image_data = {"file": ("../../fixture.png", png, "image/png")}
    original = await shop.owner.put(image, files=image_data)
    assert original.status_code == 200, original.text
    file = image_path("reward-images", shop.merchant, original.json()["image_path"])
    assert file.is_file()
    assert (await shop.clerk.get(image)).headers["content-type"] == "image/png"
    assert (await shop.clerk.put(image, files=image_data)).status_code == 403
    tenant = await make_tenant("Other image tenant")
    foreign = await make_user(
        "foreign-image-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    async with browser() as outside:
        assert (await login(outside, foreign.username)).status_code == 200
        assert (await outside.get(image)).status_code == 404
        assert (await outside.put(image, files=image_data)).status_code == 404
    replacement = await shop.owner.put(image, files=image_data)
    assert replacement.status_code == 200 and not file.exists()
    file = image_path("reward-images", shop.merchant, replacement.json()["image_path"])
    assert (await shop.owner.delete(image)).status_code == 204 and not file.exists()
    assert (await shop.owner.get(image)).status_code == 404
    uploaded = await shop.owner.put(image, files=image_data)
    assert uploaded.status_code == 200
    file = image_path("reward-images", shop.merchant, uploaded.json()["image_path"])
    assert (await shop.owner.delete(path)).status_code == 204 and not file.exists()
    assert (await shop.owner.get(path)).status_code == 404


async def snapshot(factory, customer):
    async with factory() as db:
        key = UUID(customer)
        total = await db.scalar(
            select(Customer.points_balance).where(Customer.id == key)
        )
        branches = (
            (
                await db.execute(
                    select(
                        CustomerBranchBalance.branch_id,
                        CustomerBranchBalance.points_balance,
                    ).where(
                        CustomerBranchBalance.customer_id == key,
                    )
                )
            )
            .tuples()
            .all()
        )
        entries = await db.scalar(select(func.count()).select_from(LoyaltyTransaction))
        allocations_count = await db.scalar(
            select(func.count()).select_from(LoyaltyTransactionAllocation)
        )
        audit = await db.scalar(select(func.count()).select_from(AuditLog))
    assert total == sum(points for _, points in branches)
    return (
        total,
        {str(branch): points for branch, points in branches},
        entries,
        allocations_count,
        audit,
    )


async def test_cross_branch_priority_reversals_and_effective_statistics(shop, factory):
    settings = (await shop.owner.get(SETTINGS)).json()
    assert settings["allow_cross_branch_redemption"] is True
    original_earn = await earn(shop.clerk, shop.customer, 3)
    await earn(shop.owner, shop.customer, 7, shop.other)
    await earn(shop.owner, shop.customer, 8, shop.third)
    current = await snapshot(factory, shop.customer)
    cost = 13
    reward = await make_reward(
        shop.owner, cost, reward_type="FIXED_DISCOUNT", reward_value="45.1255"
    )
    assert reward["is_active"] is True and reward["currency"] == "ILS"
    disabled = await shop.owner.patch(
        SETTINGS, json={"allow_cross_branch_redemption": False}
    )
    assert disabled.json()["version"] == settings["version"] + 1
    view, restricted = await prepare(shop.clerk, shop.customer, reward)
    assert view["points_balance"] == 18 and view["redeemable_balance"] == 3
    assert (
        view["selected_reward"]["eligible"] is False
        and view["rewards"]["items"][0]["eligible"] is False
    )
    assert view["expected_remaining_balance"] is None
    denied = await shop.clerk.post(CONFIRM, json=restricted)
    assert denied.status_code == 409 and "Insufficient" in denied.text
    assert (await snapshot(factory, shop.customer))[:4] == current[:4]

    assert (
        await shop.owner.patch(SETTINGS, json={"allow_cross_branch_redemption": True})
    ).status_code == 200
    assert (await shop.clerk.post(CONFIRM, json=restricted)).status_code == 409
    branch_status = f"/api/v1/merchants/{shop.merchant}/branches/{shop.third}/status"
    assert (
        await shop.admin.put(branch_status, json={"is_active": False})
    ).status_code == 200
    view, valid = await prepare(shop.clerk, shop.customer, reward)
    assert (
        view["selected_reward"]["eligible"] is True
        and view["expected_remaining_balance"] == 5
    )
    assert (
        await shop.clerk.post(CONFIRM, json={**valid, "branch_id": shop.other})
    ).status_code == 403
    executed = await shop.clerk.post(CONFIRM, json=valid)
    assert executed.status_code == 201, executed.text
    tx = executed.json()
    assert (
        tx["transaction_type"] == "REDEEM"
        and tx["points_delta"] == -cost
        and tx["purchase_amount"] is None
    )
    assert (tx["currency"], tx["balance_before"], tx["balance_after"]) == ("ILS", 18, 5)
    assert Decimal(tx["reward_snapshot"]["reward_value"]) == Decimal("45.1255")
    assert allocations(tx) == {shop.branch: -3}
    a, b = sorted([shop.other, shop.third])
    expected = {shop.branch: -3, a: -current[1][a], b: -(10 - current[1][a])}
    owner_record = (await shop.owner.get(f"{TRANSACTIONS}/{tx['id']}")).json()
    assert allocations(owner_record) == expected
    assert (await shop.second.get(f"{TRANSACTIONS}/{tx['id']}")).status_code == 404
    assert (await shop.second.get(f"{TRANSACTIONS}?branch_id={shop.branch}")).json()[
        "total"
    ] == 0
    rejection = await shop.clerk.post(
        reverse_path(original_earn),
        json={"reason": "Correction", "idempotency_key": str(uuid4())},
    )
    assert rejection.status_code == 409 and "original earning branch" in rejection.text

    details = (await shop.clerk.get(f"{CUSTOMERS}/{shop.customer}")).json()["loyalty"]
    assert details["branch_balances"] == [
        {"branch_id": shop.branch, "points_balance": 0}
    ]
    assert (
        details["total_visits"],
        details["total_effective_redeemed_points"],
        details["effective_redemption_count"],
    ) == (1, 13, 1)
    assert Decimal(details["purchases_by_currency"][0]["total_amount"]) == 30
    assert details["redemption_history"]["items"] == [tx]

    changed = await shop.owner.patch(
        f"{REWARDS}/{reward['id']}",
        json={"name_ar": "اسم تجريبي", "name_en": "Updated", "is_active": False},
    )
    assert changed.status_code == 200
    assert (
        await shop.owner.patch(
            SETTINGS, json={"allow_cross_branch_redemption": False, "currency": "EUR"}
        )
    ).status_code == 200
    assert (await shop.clerk.post(CONFIRM, json=valid)).json() == tx
    assert (
        await shop.clerk.post(CONFIRM, json={**valid, "balance_revision": "0" * 64})
    ).status_code == 409
    assert (
        await shop.clerk.post(
            PREVIEW, json={"customer_id": shop.customer, "reward_id": reward["id"]}
        )
    ).status_code == 404
    reason = {
        "reason": "Benefit reversed",
        "idempotency_key": str(uuid4()),
        "branch_id": shop.branch,
    }
    assert (await shop.owner.post(reverse_path(tx), json=reason)).status_code == 422
    restored = await shop.owner.post(
        reverse_path(tx), json={**reason, "benefit_reversed_confirmed": True}
    )
    assert restored.status_code == 201, restored.text
    reversal = restored.json()
    assert allocations(reversal) == {
        source: -delta for source, delta in expected.items()
    }
    assert (
        reversal["reward_snapshot"] == owner_record["reward_snapshot"]
        and reversal["currency"] == "ILS"
    )
    assert (await snapshot(factory, shop.customer))[:2] == current[:2]
    assert (await shop.owner.get(f"{TRANSACTIONS}/{tx['id']}")).json() == owner_record
    detail = (
        await shop.owner.get(
            f"{CUSTOMERS}/{shop.customer}?redemption_branch_id={shop.other}"
        )
    ).json()["loyalty"]
    assert detail["redeemable_balance"] == 7 and detail["total_visits"] == 3
    assert Decimal(detail["purchases_by_currency"][0]["total_amount"]) == 180
    assert (
        detail["total_effective_redeemed_points"],
        detail["effective_redemption_count"],
    ) == (0, 0)
    assert detail["redemption_history"]["items"] == [owner_record]
    assert (await shop.owner.delete(f"{REWARDS}/{reward['id']}")).status_code == 409
    prefix = f"/api/v1/merchants/{shop.merchant}"
    aggregate = (await shop.admin.get(f"{prefix}/loyalty/statistics")).json()
    assert (
        aggregate["total_visits"] == 3
        and aggregate["total_effective_redeemed_points"] == 0
    )
    async with factory() as db:
        history = (
            await db.scalars(
                select(AuditLog).where(AuditLog.action == "loyalty.reversal")
            )
        ).all()
        assert (
            len(history) == 1
            and history[0].details["benefit_reversed_confirmed"] is True
        )


async def test_preview_balance_and_reward_revisions_and_earning_race(shop, factory):
    await earn(shop.clerk, shop.customer, 10)
    reward = await make_reward(shop.owner)
    _, stale_reward = await prepare(shop.clerk, shop.customer, reward)
    assert (
        await shop.owner.patch(f"{REWARDS}/{reward['id']}", json={"points_required": 6})
    ).status_code == 200
    assert (await shop.clerk.post(CONFIRM, json=stale_reward)).status_code == 409
    _, valid = await prepare(shop.clerk, shop.customer, reward)
    earning = await prepare_earning(shop.second, shop.customer, 1)
    outcomes = await asyncio.gather(
        shop.clerk.post(CONFIRM, json=valid),
        shop.second.post(TRANSACTIONS, json=earning),
    )
    assert sorted(response.status_code for response in outcomes) == [201, 409], [
        r.text for r in outcomes
    ]
    total, _, count, _, _ = await snapshot(factory, shop.customer)
    assert count == 2 and total == (4 if outcomes[0].status_code == 201 else 11)
    _, request = await prepare(shop.clerk, shop.customer, reward)
    if total < 6:
        await earn(shop.clerk, shop.customer, 3)
        _, request = await prepare(shop.clerk, shop.customer, reward)
    results = await asyncio.gather(
        *(shop.clerk.post(CONFIRM, json=request) for _ in range(2))
    )
    assert all(response.status_code == 201 for response in results)
    assert results[0].json() == results[1].json()


async def test_reward_delete_serializes_against_confirmation_and_concurrent_reversal(
    shop, monkeypatch
):
    await earn(shop.clerk, shop.customer, 8)
    reward = await make_reward(shop.owner)
    _, valid = await prepare(shop.clerk, shop.customer, reward)
    read_lock, delete_arrived, release = (
        asyncio.Event(),
        asyncio.Event(),
        asyncio.Event(),
    )
    scoped = catalog.scoped_reward

    async def pause(db, merchant_id, reward_id, **kwargs):
        if kwargs.get("update_lock"):
            delete_arrived.set()
        result = await scoped(db, merchant_id, reward_id, **kwargs)
        if kwargs.get("lock"):
            read_lock.set()
            await asyncio.wait_for(release.wait(), 5)
        return result

    monkeypatch.setattr(catalog, "scoped_reward", pause)
    async with asyncio.TaskGroup() as tasks:
        confirmation = tasks.create_task(shop.clerk.post(CONFIRM, json=valid))
        try:
            await asyncio.wait_for(read_lock.wait(), 5)
            deleting = tasks.create_task(shop.owner.delete(f"{REWARDS}/{reward['id']}"))
            await asyncio.wait_for(delete_arrived.wait(), 5)
            assert not deleting.done()
        finally:
            release.set()
    assert (
        confirmation.result().status_code == 201
        and deleting.result().status_code == 409
    )
    tx = confirmation.result().json()
    reason = {"reason": "Canceled", "benefit_reversed_confirmed": True}
    outcomes = await asyncio.gather(
        shop.clerk.post(
            reverse_path(tx), json={**reason, "idempotency_key": str(uuid4())}
        ),
        shop.owner.post(
            reverse_path(tx),
            json={**reason, "idempotency_key": str(uuid4()), "branch_id": shop.other},
        ),
    )
    assert sorted(response.status_code for response in outcomes) == [201, 409]
    latest = next(
        response.json() for response in outcomes if response.status_code == 201
    )
    assert (
        await shop.owner.post(
            reverse_path(latest),
            json={
                **reason,
                "idempotency_key": str(uuid4()),
                "branch_id": shop.branch,
            },
        )
    ).status_code == 409


async def test_atomic_redemption_rolls_back_balances_allocations_ledger_and_audit(
    shop, factory, monkeypatch
):
    original = await earn(shop.clerk, shop.customer, 10)
    reward = await make_reward(shop.owner)
    _, valid = await prepare(shop.clerk, shop.customer, reward)
    before = await snapshot(factory, shop.customer)
    audit = ledger.record

    def fail(*args, **kwargs):
        audit(*args, **kwargs)
        raise RuntimeError("Synthetic Task 06 audit failure")

    with monkeypatch.context() as patch:
        patch.setattr(ledger, "record", fail)
        assert (await shop.clerk.post(CONFIRM, json=valid)).status_code == 500
    assert await snapshot(factory, shop.customer) == before
    assert (await shop.clerk.post(CONFIRM, json=valid)).status_code == 201

    for statement, error in (
        ("UPDATE loyalty_transaction_allocations SET points_delta = 0", "immutable"),
        ("DELETE FROM loyalty_transaction_allocations", "immutable"),
        ("TRUNCATE loyalty_transaction_allocations", "immutable"),
        (
            "UPDATE customers SET points_balance = points_balance + 1",
            "does not match branch balances",
        ),
        (
            "UPDATE customer_branch_balances SET points_balance = -1",
            "ck_customer_branch_balances_points",
        ),
        ("TRUNCATE customer_branch_balances", "cannot be truncated"),
        (
            "INSERT INTO loyalty_transaction_allocations (merchant_id, transaction_id, branch_id, points_delta) "
            "VALUES (:merchant, :tx, :other, 0)",
            "do not match the transaction",
        ),
        (
            "INSERT INTO loyalty_transaction_allocations (merchant_id, transaction_id, branch_id, points_delta) "
            "VALUES (:merchant, :tx, gen_random_uuid(), 0)",
            "fk_loyalty_allocations_branch",
        ),
    ):
        with pytest.raises(IntegrityError, match=error):
            async with factory.begin() as db:
                await db.execute(
                    text(statement),
                    {
                        "merchant": shop.merchant,
                        "tx": UUID(original["id"]),
                        "other": UUID(shop.other),
                    },
                )
    assert (await snapshot(factory, shop.customer))[:4] == (5, {shop.branch: 5}, 2, 2)


async def test_redemption_reversal_rejects_overflow_after_new_earning(shop, factory):
    await earn(shop.clerk, shop.customer, 1)
    reward = await make_reward(shop.owner, 1)
    _, request = await prepare(shop.clerk, shop.customer, reward)
    redeemed = await shop.clerk.post(CONFIRM, json=request)
    assert redeemed.status_code == 201
    quotient, remainder = divmod(MAX_BALANCE, 99)
    for points_per_rule, amount_units in ((99, quotient), (1, remainder)):
        configured = await shop.owner.patch(
            SETTINGS,
            json={
                "points_per_rule": points_per_rule,
                "purchase_amount_per_rule": "0.0001",
            },
        )
        assert configured.status_code == 200
        payload = {
            "customer_id": shop.customer,
            "purchase_amount": str(Decimal(amount_units).scaleb(-4)),
        }
        preview = (
            await shop.clerk.post(f"{LOYALTY}/earn/preview", json=payload)
        ).json()
        result = await shop.clerk.post(
            TRANSACTIONS,
            json={
                **payload,
                "expected_balance_before": preview["balance_before"],
                "settings_version": preview["settings_version"],
                "idempotency_key": str(uuid4()),
            },
        )
        assert result.status_code == 201, result.text
    assert (await snapshot(factory, shop.customer))[0] == MAX_BALANCE
    prior = await snapshot(factory, shop.customer)
    reversal = await shop.clerk.post(
        reverse_path(redeemed.json()),
        json={
            "reason": "Canceled",
            "benefit_reversed_confirmed": True,
            "idempotency_key": str(uuid4()),
        },
    )
    assert reversal.status_code == 409 and "exceed" in reversal.text
    assert await snapshot(factory, shop.customer) == prior


@pytest.mark.parametrize(
    ("scope", "expected"),
    [
        ("customer", 404),
        ("employee", 401),
        ("branch", 401),
        ("merchant", 401),
        ("permission", 403),
        ("reward", 409),
    ],
)
async def test_confirm_revalidates_current_operational_state(
    shop, factory, monkeypatch, scope, expected
):
    await earn(shop.clerk, shop.customer, 8)
    reward = await make_reward(shop.owner)
    _, request = await prepare(shop.clerk, shop.customer, reward)
    reached, release = asyncio.Event(), asyncio.Event()
    current = redemption.lock_staff_scope

    async def wait_for_change(db, actor, permission, **options):
        reached.set()
        await asyncio.wait_for(release.wait(), 5)
        return await current(db, actor, permission, **options)

    monkeypatch.setattr(redemption, "lock_staff_scope", wait_for_change)
    prefix = f"/api/v1/merchants/{shop.merchant}"
    employee = f"/api/v1/my/employees/{shop.clerk_id}"
    paths = {
        "customer": (shop.owner, f"{CUSTOMERS}/{shop.customer}/status"),
        "employee": (shop.owner, f"{employee}/status"),
        "branch": (shop.admin, f"{prefix}/branches/{shop.branch}/status"),
        "merchant": (shop.admin, f"{prefix}/status"),
        "permission": (shop.owner, f"{employee}/permissions"),
    }
    async with asyncio.TaskGroup() as tasks:
        pending = tasks.create_task(shop.clerk.post(CONFIRM, json=request))
        try:
            await asyncio.wait_for(reached.wait(), 5)
            if scope == "reward":
                changed = await shop.owner.patch(
                    f"{REWARDS}/{reward['id']}", json={"is_active": False}
                )
            else:
                editor, path = paths[scope]
                payload = (
                    {"permissions": [REWARDS_VIEW]}
                    if scope == "permission"
                    else {"is_active": False}
                )
                changed = await editor.put(path, json=payload)
            assert changed.status_code == 200
        finally:
            release.set()
    assert pending.result().status_code == expected, pending.result().text
    assert (await snapshot(factory, shop.customer))[:4] == (8, {shop.branch: 8}, 1, 1)


async def test_independent_permissions_and_cross_tenant_access(
    shop, browser, factory, make_tenant, make_user, login
):
    foreign = await make_tenant("Foreign Rewards")
    outsider = await make_user(
        "outsider-owner", role=RoleName.MERCHANT_OWNER, tenant=foreign
    )
    outsider_clerk = await make_user("outsider-clerk", tenant=foreign)
    local_reward = await make_reward(shop.owner)
    await earn(shop.clerk, shop.customer, 10)
    code = (await shop.owner.get(f"{CUSTOMERS}/{shop.customer}")).json()["loyalty_code"]
    async with browser() as owner, browser() as employee:
        assert (await login(owner, outsider.username)).status_code == 200
        assert (await login(employee, outsider_clerk.username)).status_code == 200
        employee_path = f"/api/v1/my/employees/{outsider_clerk.id}/permissions"
        assert (
            await owner.put(employee_path, json={"permissions": GRANTS})
        ).status_code == 200
        foreign_customer = await register(owner, str(foreign[1][0].id))
        foreign_reward = await make_reward(owner)
        await earn(employee, foreign_customer, 10)
        assert (
            await employee.get(f"{REWARDS}/{local_reward['id']}")
        ).status_code == 404
        assert (
            await shop.owner.patch(
                f"{REWARDS}/{foreign_reward['id']}",
                json={"name_ar": "اسم تجريبي", "name_en": "Blocked"},
            )
        ).status_code == 404
        assert (
            await shop.clerk.post(
                PREVIEW,
                json={"customer_id": shop.customer, "reward_id": foreign_reward["id"]},
            )
        ).status_code == 404
        assert (
            await shop.clerk.post(
                PREVIEW,
                json={"customer_id": foreign_customer, "reward_id": local_reward["id"]},
            )
        ).status_code == 404
        assert (
            await employee.post(LOOKUP, json={"loyalty_code": code})
        ).status_code == 404
        assert (
            await shop.owner.post(
                PREVIEW,
                json={"customer_id": shop.customer, "branch_id": str(foreign[1][0].id)},
            )
        ).status_code == 404
        assert (
            await shop.clerk.post(
                REWARDS,
                json={
                    "name_ar": "اسم تجريبي",
                    "name_en": "Blocked",
                    "reward_type": "FREE_ITEM",
                    "points_required": 1,
                },
            )
        ).status_code == 403
    grant_path = f"/api/v1/my/employees/{shop.clerk_id}/permissions"
    assert (
        await shop.owner.put(grant_path, json={"permissions": [REWARDS_VIEW]})
    ).status_code == 200
    assert (await shop.clerk.get(REWARDS)).json()["total"] == 1
    assert (
        await shop.clerk.post(PREVIEW, json={"customer_id": shop.customer})
    ).status_code == 403
    assert (
        await shop.owner.put(grant_path, json={"permissions": [REWARDS_REDEEM]})
    ).status_code == 200
    assert (await shop.clerk.get(REWARDS)).status_code == 403
    assert (await shop.clerk.get(f"{CUSTOMERS}/{shop.customer}")).status_code == 403
    lookup = await shop.clerk.post(LOOKUP, json={"loyalty_code": code})
    assert lookup.json()["items"] == [
        {
            "id": shop.customer,
            "full_name": "Redemption Customer",
            "loyalty_code": code,
            "points_balance": 10,
        }
    ]
    phone = await shop.clerk.post(LOOKUP, json={"search": "+1 (202) 555-0143"})
    name = await shop.clerk.post(LOOKUP, json={"search": "redemption"})
    search_page = {
        **lookup.json(),
        "items": [{"id": shop.customer, "full_name": "Redemption Customer"}],
    }
    assert phone.json() == name.json() == search_page
    _, valid = await prepare(shop.clerk, shop.customer, local_reward)
    assert (await shop.admin.post(CONFIRM, json=valid)).status_code == 403
    assert (
        await shop.clerk.post(CONFIRM, json={**valid, "allocations": []})
    ).status_code == 422
    redeemed = await shop.clerk.post(CONFIRM, json=valid)
    assert redeemed.status_code == 201
    foreign_branch = foreign[1][1].id
    for statement, constraint in (
        (
            "INSERT INTO customer_branch_balances (merchant_id, customer_id, branch_id) VALUES (:merchant, :foreign_customer, :branch)",
            "fk_customer_branch_balances_customer",
        ),
        (
            "INSERT INTO loyalty_transaction_allocations (merchant_id, transaction_id, branch_id, points_delta) "
            "VALUES (:merchant, :transaction, :foreign_branch, 0)",
            "fk_loyalty_allocations_branch",
        ),
        (
            """INSERT INTO loyalty_transactions (id, merchant_id, branch_id, customer_id, actor_user_id,
                 transaction_type, currency, points_delta, balance_before, balance_after, settings_snapshot,
                 reward_id, reward_snapshot, idempotency_key, request_hash)
             SELECT gen_random_uuid(), merchant_id, branch_id, customer_id, actor_user_id, transaction_type,
                 currency, points_delta, balance_before, balance_after, settings_snapshot, :reward,
                 reward_snapshot, gen_random_uuid(), request_hash FROM loyalty_transactions WHERE id = :transaction""",
            "fk_loyalty_transactions_reward",
        ),
    ):
        with pytest.raises(IntegrityError, match=constraint):
            async with factory.begin() as db:
                await db.execute(
                    text(statement),
                    {
                        "merchant": shop.merchant,
                        "foreign_customer": UUID(foreign_customer),
                        "branch": UUID(shop.branch),
                        "transaction": UUID(redeemed.json()["id"]),
                        "foreign_branch": foreign_branch,
                        "reward": UUID(foreign_reward["id"]),
                    },
                )
    assert (await snapshot(factory, shop.customer))[0] == 5
    support = f"/api/v1/merchants/{shop.merchant}/rewards"
    assert (await shop.owner.get(support)).status_code == 403
    assert (await shop.admin.get(support)).json()["total"] == 1
    assert (await shop.admin.get(f"{support}/{local_reward['id']}")).json()[
        "id"
    ] == local_reward["id"]
    assert (
        await shop.admin.get(f"{support}/{foreign_reward['id']}")
    ).status_code == 404
    async with factory() as db:
        events = (
            await db.scalars(
                select(AuditLog).where(AuditLog.actor_user_id == shop.admin_id)
            )
        ).all()
        assert {event.action for event in events} == {
            "reward.support_list",
            "reward.support_view",
        }


async def test_branch_balance_and_history_queries_are_batched(shop, factory):
    for branch in (shop.branch, shop.other, shop.third):
        await earn(shop.owner, shop.customer, 3, branch)
    reward = await make_reward(shop.owner, 8)
    engine = factory.kw["bind"].sync_engine
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.strip())

    event.listen(engine, "before_cursor_execute", capture)
    try:
        preview, valid = await prepare(shop.clerk, shop.customer, reward)
        preview_queries = statements.copy()
        assert preview["redeemable_balance"] == 9
        statements.clear()
        result = await shop.clerk.post(CONFIRM, json=valid)
        confirmation_queries = statements.copy()
        assert result.status_code == 201, result.text
        statements.clear()
        profile = await shop.owner.get(
            f"{CUSTOMERS}/{shop.customer}?redemption_branch_id={shop.branch}"
        )
        detail_queries = statements.copy()
        assert profile.status_code == 200, profile.text
    finally:
        event.remove(engine, "before_cursor_execute", capture)

    for queries in (preview_queries, confirmation_queries, detail_queries):
        assert (
            sum(
                query.startswith("SELECT") and "customer_branch_balances" in query
                for query in queries
            )
            == 1
        )
    assert (
        sum(
            query.startswith("INSERT INTO customer_branch_balances")
            for query in confirmation_queries
        )
        == 1
    )
    assert (
        sum(
            query.startswith("INSERT INTO loyalty_transaction_allocations")
            for query in confirmation_queries
        )
        == 1
    )
    assert (
        sum(
            query.startswith("SELECT") and "GROUP BY" in query
            for query in detail_queries
        )
        == 1
    )
    print(
        f"Task 06 three-branch SQL statements: preview {len(preview_queries)}, "
        f"confirm {len(confirmation_queries)}, customer detail {len(detail_queries)}"
    )


async def test_quantity_program_and_private_branch_reward_progress(
    shop, browser, factory
):
    from app.features.branches.model import Branch

    private = "/api/v1/public/customers/wallet-session/rewards"
    configured = await shop.owner.patch(
        SETTINGS,
        json={
            "earning_mode": "QUANTITY_BASED",
            "points_per_rule": 1,
            "allow_cross_branch_redemption": False,
        },
    )
    assert configured.is_success, configured.text
    reward = await make_reward(shop.owner, points=9)
    async with factory() as db:
        registration_code = await db.scalar(
            select(Branch.registration_code).where(Branch.id == UUID(shop.other))
        )
    async with browser() as member, browser() as visitor:
        registration = await member.post(
            f"/api/v1/public/customers/enroll/{registration_code}",
            json={
                "full_name": "Quantity Member",
                "date_of_birth": "1995-02-28",
                "phone": "+12025550191",
            },
        )
        assert registration.status_code == 202, registration.text
        start = await member.get(private)
        assert start.is_success and start.headers["cache-control"] == "no-store", (
            start.text
        )
        (first,) = start.json()["rewards"]["items"]
        assert first["remaining_points"] == 9 and not first["eligible"]
        assert (await visitor.get(private)).status_code == 401
        async with factory() as db:
            customer = await db.scalar(
                select(Customer.id).where(Customer.phone == "+12025550191")
            )
        data = {"customer_id": str(customer), "branch_id": shop.other}
        assert (
            await shop.owner.post(f"{LOYALTY}/earn/preview", json=data)
        ).status_code == 422
        assert (
            await shop.owner.post(
                f"{LOYALTY}/earn/preview", json={**data, "purchase_quantity": 0}
            )
        ).status_code == 422
        data["purchase_quantity"] = 9
        preview = await shop.owner.post(f"{LOYALTY}/earn/preview", json=data)
        assert (
            preview.status_code == 200 and preview.json()["calculated_points"] == 9
        ), preview.text
        payload = {
            **data,
            "idempotency_key": str(uuid4()),
            "settings_version": preview.json()["settings_version"],
            "expected_balance_before": preview.json()["balance_before"],
        }
        result = await shop.owner.post(TRANSACTIONS, json=payload)
        assert result.status_code == 201 and result.json()["purchase_quantity"] == 9, (
            result.text
        )
        repeated = await shop.owner.post(TRANSACTIONS, json=payload)
        assert repeated.is_success and repeated.json()["id"] == result.json()["id"]
        assert (
            await shop.owner.post(
                TRANSACTIONS, json={**payload, "purchase_quantity": 8}
            )
        ).status_code == 409
        progress = (await member.get(private)).json()
        assert progress["redeemable_balance"] == 9
        assert progress["rewards"]["items"][0]["eligible"]
        unavailable, wrong_branch = await prepare(
            shop.owner, str(customer), reward, branch=shop.branch
        )
        assert not unavailable["selected_reward"]["eligible"]
        assert (await shop.owner.post(CONFIRM, json=wrong_branch)).status_code == 409
        _, planned = await prepare(shop.owner, str(customer), reward, branch=shop.other)
        redeemed = await shop.owner.post(CONFIRM, json=planned)
        assert redeemed.is_success, redeemed.text
        assert (await member.get(private)).json()["redeemable_balance"] == 0
        analytics = await shop.owner.get(
            "/api/v1/analytics/merchant/loyalty",
            params={
                "branch_id": shop.other,
                "preset": "TODAY",
                "include_reward_counts": True,
            },
        )
        assert analytics.is_success, analytics.text
        values = analytics.json()
        assert values["reward_count"] == values["active_reward_count"] == 1
        assert values["activity"]["redemptions"]["current"] == 1
        assert values["activity"]["redeemed_points"]["current"] == 9
        assert values["rewards"]["items"][0]["reward_id"] == reward["id"]


async def test_employee_service_respects_live_settings_and_cross_branch_redemption(
    shop,
):
    settings = await shop.clerk.get(SETTINGS)
    assert settings.status_code == 200
    assert (
        await shop.clerk.patch(SETTINGS, json={"allow_cross_branch_redemption": True})
    ).status_code == 403
    assert (
        await shop.owner.patch(SETTINGS, json={"allow_cross_branch_redemption": False})
    ).status_code == 200
    reward = await make_reward(shop.owner, points=5)
    await earn(shop.clerk, shop.customer, 10)
    preview, blocked = await prepare(shop.second, shop.customer, reward)
    assert preview["branch_id"] == shop.other
    assert (
        preview["redeemable_balance"] == 0
        and not preview["selected_reward"]["eligible"]
    )
    assert (await shop.second.post(CONFIRM, json=blocked)).status_code == 409
    assert (
        await shop.second.post(
            PREVIEW,
            json={
                "customer_id": shop.customer,
                "branch_id": shop.branch,
            },
        )
    ).status_code == 403

    assert (
        await shop.owner.patch(SETTINGS, json={"allow_cross_branch_redemption": True})
    ).status_code == 200
    preview, allowed = await prepare(shop.second, shop.customer, reward)
    assert (
        preview["redeemable_balance"] == 10 and preview["selected_reward"]["eligible"]
    )
    outcome = await shop.second.post(CONFIRM, json=allowed)
    assert outcome.status_code == 201, outcome.text
    assert outcome.json()["branch_id"] == shop.other
    assert allocations(outcome.json()) == {}
    owner_view = await shop.owner.get(f"{TRANSACTIONS}/{outcome.json()['id']}")
    assert owner_view.status_code == 200
    assert allocations(owner_view.json()) == {shop.branch: -5}
    source = await shop.clerk.get(TRANSACTIONS)
    assert source.status_code == 200
    assert all(row["branch_id"] == shop.branch for row in source.json()["items"])
    assert (
        await shop.owner.put(
            f"/api/v1/my/employees/{shop.clerk_id}/permissions",
            json={
                "permissions": [REWARDS_REDEEM],
            },
        )
    ).status_code == 200
    assert (await shop.clerk.get(SETTINGS)).status_code == 403


async def test_stamp_switch_preserves_history_and_redeems_whole_units(shop):
    owner = shop.owner
    initial = (await owner.get(SETTINGS)).json()
    assert (await owner.get("/api/v1/my/merchant")).json()["program_type"] == "POINTS"
    old = await make_reward(owner, points=7)
    before = await earn(shop.second, shop.customer, 7)
    switch = f"{SETTINGS}/program"
    request = {"program_type": "STAMPS", "expected_version": initial["version"]}
    blocked = await owner.post(switch, json=request)
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "LOYALTY_BALANCES_OUTSTANDING"
    _, redemption = await prepare(shop.second, shop.customer, old)
    assert (await shop.second.post(CONFIRM, json=redemption)).is_success

    switched = await owner.post(switch, json=request)
    assert switched.is_success, switched.text
    assert switched.json()["program_type"] == "STAMPS"
    assert (await owner.get("/api/v1/my/merchant")).json()["program_type"] == "STAMPS"
    assert (
        await owner.post(switch, json={**request, "program_type": "POINTS"})
    ).status_code == 409
    configured = await owner.patch(
        SETTINGS, json={"earning_mode": "QUANTITY_BASED", "points_per_rule": 1}
    )
    assert configured.is_success, configured.text

    products = f"{LOYALTY}/products"
    local = await owner.post(
        products, json={"name_en": "Tea", "name_ar": "شاي", "branch_id": shop.other}
    )
    assert local.status_code == 201, local.text
    product = local.json()
    available = await shop.second.get(products)
    assert [item["id"] for item in available.json()["items"]] == [product["id"]]
    assert not (await shop.clerk.get(products)).json()["items"]

    lookup = f"{LOYALTY}/customer-lookup"
    phone = {"phone": "+1 (202) 555-0143"}
    assert (await shop.second.post(lookup, json=phone)).json()["id"] == shop.customer
    assert (await shop.clerk.post(lookup, json=phone)).status_code == 404
    purchase = {
        "customer_id": shop.customer,
        "branch_id": shop.other,
        "products": [{"product_id": product["id"], "quantity": 13}],
    }
    path = f"{LOYALTY}/earn/preview"
    for bad_items in (
        [],
        purchase["products"] * 2,
        [{"product_id": str(uuid4()), "quantity": 13}],
    ):
        assert (
            await owner.post(path, json={**purchase, "products": bad_items})
        ).status_code == 422
    assert (
        await owner.post(path, json={**purchase, "branch_id": shop.branch})
    ).status_code == 422
    for quantity in (-1, 1.5):
        assert (
            await owner.post(
                path,
                json={
                    **purchase,
                    "products": [{"product_id": product["id"], "quantity": quantity}],
                    "purchase_amount": "45",
                },
            )
        ).status_code == 422
    desserts = {**purchase, "products": [], "purchase_amount": "50"}
    no_stamps = await shop.second.post(path, json=desserts)
    assert no_stamps.status_code == 200, no_stamps.text
    assert (
        no_stamps.json()["calculated_points"] == no_stamps.json()["balance_after"] == 0
    )
    zero_input = {
        **desserts,
        "settings_version": no_stamps.json()["settings_version"],
        "expected_balance_before": "0",
        "idempotency_key": str(uuid4()),
    }
    recorded = await shop.second.post(TRANSACTIONS, json=zero_input)
    assert recorded.status_code == 201, recorded.text
    assert recorded.json()["purchase_amount"] == "50.0000"
    assert recorded.json()["points_delta"] == 0
    replay = await shop.second.post(TRANSACTIONS, json=zero_input)
    assert replay.json()["id"] == recorded.json()["id"]
    assert (
        await shop.second.post(path, json={**desserts, "purchase_amount": "0"})
    ).status_code == 422
    assert (await shop.clerk.post(path, json=desserts)).status_code == 403
    one = await owner.post(
        path,
        json={
            **purchase,
            "purchase_amount": "65",
            "products": [{"product_id": product["id"], "quantity": 1}],
        },
    )
    assert one.is_success and one.json()["calculated_points"] == 1
    purchase["purchase_amount"] = "45"
    preview = await shop.second.post(path, json=purchase)
    assert preview.is_success, preview.text
    assert preview.json()["calculated_points"] == 13
    payload = {
        **purchase,
        "settings_version": preview.json()["settings_version"],
        "expected_balance_before": "0",
        "idempotency_key": str(uuid4()),
    }
    stamped = await shop.second.post(TRANSACTIONS, json=payload)
    assert stamped.status_code == 201, stamped.text
    assert stamped.json()["program_type"] == "STAMPS"
    assert (await shop.second.post(TRANSACTIONS, json=payload)).json()[
        "id"
    ] == stamped.json()["id"]

    assert (
        await shop.second.post(
            PREVIEW,
            json={
                "customer_id": shop.customer,
                "reward_id": old["id"],
            },
        )
    ).status_code == 404
    new = await make_reward(owner, points=10, replace_active_reward_id=old["id"])
    assert new["program_type"] == "STAMPS"
    _, redemption = await prepare(shop.second, shop.customer, new)
    redeemed = await shop.second.post(CONFIRM, json=redemption)
    assert redeemed.is_success, redeemed.text
    assert redeemed.json()["balance_after"] == 3
    history = await owner.get(TRANSACTIONS, params={"include_summary": True})
    assert history.is_success, history.text
    assert history.json()["summary"] == {
        "program_type": "STAMPS",
        "earned_points": 13,
        "redeemed_points": 10,
        "net_points": 3,
        "recorded_purchases": [
            {"currency": before["currency"], "total_amount": "165.0000"}
        ],
    }
    for scope in ({}, {"branch_id": shop.other}):
        dashboard = await owner.get(
            "/api/v1/analytics/merchant/dashboard", params=scope
        )
        assert dashboard.is_success, dashboard.text
        zero = next(
            row
            for row in dashboard.json()["recent_transactions"]
            if row["id"] == recorded.json()["id"]
        )
        assert zero["points_delta"] == 0 and zero["purchase_amount"] == "50.0000"
    original = await owner.get(TRANSACTIONS, params={"program_type": "POINTS"})
    assert {row["program_type"] for row in original.json()["items"]} == {"POINTS"}
    assert before["id"] in {row["id"] for row in original.json()["items"]}
    reversal = await owner.post(
        reverse_path(recorded.json()),
        json={
            "branch_id": shop.other,
            "reason": "Returned non-qualifying purchase",
            "idempotency_key": str(uuid4()),
        },
    )
    assert reversal.status_code == 201, reversal.text
    assert (
        reversal.json()["points_delta"] == 0 and reversal.json()["balance_after"] == 3
    )
    after_return = await owner.get(TRANSACTIONS, params={"include_summary": True})
    assert after_return.json()["summary"]["recorded_purchases"] == [
        {"currency": before["currency"], "total_amount": "115.0000"}
    ]


async def test_editing_eligible_products_invalidates_pending_stamp_previews_and_restores_points_rules(
    shop,
):
    owner = shop.owner
    products = f"{LOYALTY}/products"
    payload = {"name_en": "Tea", "name_ar": "شاي", "branch_id": shop.other}
    assert (await owner.post(products, json=payload)).status_code == 409
    original = await owner.patch(
        SETTINGS, json={"earning_mode": "VISIT_BASED", "points_per_rule": 3}
    )
    assert original.is_success
    changed = await owner.post(
        f"{SETTINGS}/program",
        json={"program_type": "STAMPS", "expected_version": original.json()["version"]},
    )
    assert changed.is_success, changed.text
    assert (
        await owner.patch(SETTINGS, json={"earning_mode": "QUANTITY_BASED"})
    ).is_success
    created = await owner.post(products, json=payload)
    assert created.status_code == 201, created.text
    product = created.json()
    product_path = f"{products}/{product['id']}"
    assert (await shop.second.put(product_path, json=payload)).status_code == 403
    assert (await owner.put(f"{products}/{uuid4()}", json=payload)).status_code == 404
    selected = await owner.get(
        products,
        params={
            "search": "شاي",
            "branch_id": shop.other,
            "is_active": True,
            "sort_direction": "desc",
        },
    )
    assert [item["id"] for item in selected.json()["items"]] == [product["id"]]
    date = (await owner.get(SETTINGS)).json()["version"]
    assert (await owner.put(product_path, json=payload)).is_success
    assert (await owner.get(SETTINGS)).json()["version"] == date
    earned = {
        "customer_id": shop.customer,
        "branch_id": shop.other,
        "products": [{"product_id": product["id"], "quantity": 5}],
    }
    preview = await owner.post(f"{LOYALTY}/earn/preview", json=earned)
    assert preview.is_success, preview.text
    inactive = await owner.put(product_path, json={**payload, "is_active": False})
    assert inactive.is_success and inactive.json()["is_active"] is False
    stale = await owner.post(
        TRANSACTIONS,
        json={
            **earned,
            "settings_version": preview.json()["settings_version"],
            "expected_balance_before": preview.json()["balance_before"],
            "idempotency_key": str(uuid4()),
        },
    )
    assert stale.status_code == 409 and stale.json()["code"] == "STALE_PREVIEW"
    assert (await owner.post(f"{LOYALTY}/earn/preview", json=earned)).status_code == 422
    settings = (await owner.get(SETTINGS)).json()
    restored = await owner.post(
        f"{SETTINGS}/program",
        json={"program_type": "POINTS", "expected_version": settings["version"]},
    )
    assert restored.is_success, restored.text
    assert restored.json()["earning_mode"] == "VISIT_BASED"
    assert restored.json()["points_per_rule"] == 3


async def test_manual_stamp_purchase_accepts_zero_only_with_positive_amount(shop):
    owner = shop.owner
    settings = (await owner.get(SETTINGS)).json()
    assert (
        await owner.post(
            f"{SETTINGS}/program",
            json={"program_type": "STAMPS", "expected_version": settings["version"]},
        )
    ).is_success
    assert (await owner.patch(SETTINGS, json={"earning_mode": "MANUAL"})).is_success
    preview_path = f"{LOYALTY}/earn/preview"
    data = {
        "customer_id": shop.customer,
        "branch_id": shop.other,
        "manual_points": 0,
        "purchase_amount": "50",
    }
    for bad in (
        {"purchase_amount": None},
        {"purchase_amount": "0"},
        {"purchase_amount": "-50"},
        {"manual_points": -1},
        {"manual_points": 1.5},
    ):
        assert (
            await shop.second.post(preview_path, json={**data, **bad})
        ).status_code == 422
    first = {**data, "manual_points": 4, "purchase_amount": "45"}
    preview = (await owner.post(preview_path, json=first)).json()
    earned = await owner.post(
        TRANSACTIONS,
        json={
            **first,
            "expected_balance_before": "0",
            "settings_version": preview["settings_version"],
            "idempotency_key": str(uuid4()),
        },
    )
    assert earned.is_success and earned.json()["balance_after"] == 4
    preview = (await shop.second.post(preview_path, json=data)).json()
    assert preview["balance_after"] == 4 and preview["calculated_points"] == 0
    confirm = {
        **data,
        "expected_balance_before": "4",
        "settings_version": preview["settings_version"],
        "idempotency_key": str(uuid4()),
    }
    result, retry = await asyncio.gather(
        *(shop.second.post(TRANSACTIONS, json=confirm) for _ in range(2))
    )
    assert result.status_code == retry.status_code == 201, result.text
    assert result.json()["id"] == retry.json()["id"]
    assert result.json()["balance_after"] == 4
    assert result.json()["purchase_amount"] == "50.0000"
    for scope in ({}, {"branch_id": shop.other}):
        report = await owner.get(
            "/api/v1/analytics/merchant/loyalty", params={"preset": "TODAY", **scope}
        )
        assert report.is_success, report.text
        activity = report.json()["activity"]
        assert activity["visits"]["current"] == 2
        assert activity["earned_points"]["current"] == 4
        assert datetime.fromisoformat(
            activity["last_activity"]
        ) == datetime.fromisoformat(result.json()["created_at"])
    dashboard = await owner.get(
        "/api/v1/analytics/merchant/dashboard",
        params={"branch_id": shop.other, "preset": "TODAY"},
    )
    assert dashboard.is_success, dashboard.text
    [purchase] = dashboard.json()["purchases"]
    assert Decimal(str(purchase["total"]["current"])) == 95


async def test_whole_voucher_quote_partial_redemption_and_replacement(shop, factory):
    await earn(shop.clerk, shop.customer, 163)
    reward = await make_reward(shop.owner, 100, reward_type="VOUCHER", reward_value="4")
    data = {"customer_id": shop.customer, "reward_id": reward["id"]}
    directory = await shop.clerk.get(CUSTOMERS)
    row = next(
        item for item in directory.json()["items"] if item["id"] == shop.customer
    )
    assert row["points_balance"] == 163 and row["voucher_balance"]["amount"] == "6"
    assert (await shop.clerk.get(f"{CUSTOMERS}/{shop.customer}")).json()[
        "voucher_balance"
    ]["amount"] == "6"
    for invalid in ("0", "-1", "1.5", "NaN", "7"):
        request = await shop.clerk.post(
            PREVIEW, json={**data, "voucher_amount": invalid}
        )
        assert request.status_code in {409, 422}
    quote, payload = await prepare(
        shop.clerk, shop.customer, reward, voucher_amount="2"
    )
    assert quote["points_to_deduct"] == 50
    assert quote["selected_reward"]["maximum_voucher_amount"] == "6"
    assert quote["remaining_voucher_amount"] == "4"
    assert (
        await shop.clerk.post(CONFIRM, json={**payload, "voucher_amount": "3"})
    ).status_code == 409
    snapshot_before = await snapshot(factory, shop.customer)
    results = await asyncio.gather(
        *(shop.clerk.post(CONFIRM, json=payload) for _ in range(2))
    )
    assert all(response.status_code == 201 for response in results), [
        r.text for r in results
    ]
    tx = results[0].json()
    assert results[1].json() == tx
    assert (tx["points_delta"], tx["balance_after"], tx["purchase_amount"]) == (
        -50,
        113,
        None,
    )
    assert (
        tx["reward_snapshot"]["redeemed_value"] == "2"
        and tx["reward_snapshot"]["reward_value"] == "4.0000"
    )
    assert (await snapshot(factory, shop.customer))[2] == snapshot_before[2] + 1

    _, stale = await prepare(shop.clerk, shop.customer, reward, voucher_amount="1")
    replacement = await make_reward(
        shop.owner, 100, reward_type="VOUCHER", reward_value="8", is_active=False
    )
    path = f"{REWARDS}/{replacement['id']}"
    conflict = await shop.owner.patch(path, json={"is_active": True})
    assert (
        conflict.status_code == 409
        and conflict.json()["code"] == "ACTIVE_REWARD_CONFLICT"
    )
    assert (await shop.owner.get(f"{REWARDS}/active")).json()["id"] == reward["id"]
    other = await make_reward(
        shop.owner, 100, reward_type="VOUCHER", reward_value="8", is_active=False
    )
    responses = await asyncio.gather(
        *(
            shop.owner.patch(
                target,
                json={"is_active": True, "replace_active_reward_id": reward["id"]},
            )
            for target in (path, f"{REWARDS}/{other['id']}")
        )
    )
    assert sorted(item.status_code for item in responses) == [200, 409]
    assert (await shop.owner.get(REWARDS, params={"is_active": True})).json()[
        "total"
    ] == 1
    assert not (await shop.owner.get(f"{REWARDS}/{reward['id']}")).json()["is_active"]
    assert (await shop.clerk.post(CONFIRM, json=stale)).status_code == 409
    assert (await shop.clerk.get(f"{CUSTOMERS}/{shop.customer}")).json()[
        "voucher_balance"
    ]["amount"] == "9"
    assert (await shop.clerk.get(f"{TRANSACTIONS}/{tx['id']}")).json()[
        "reward_snapshot"
    ] == tx["reward_snapshot"]
    reversal = await shop.owner.post(
        reverse_path(tx),
        json={
            "branch_id": shop.branch,
            "reason": "Returned voucher",
            "idempotency_key": str(uuid4()),
            "benefit_reversed_confirmed": True,
        },
    )
    assert reversal.status_code == 201, reversal.text
    assert reversal.json()["balance_after"] == 163
    report = (await shop.owner.get("/api/v1/analytics/merchant/loyalty")).json()
    assert report["activity"]["visits"]["current"] == 1

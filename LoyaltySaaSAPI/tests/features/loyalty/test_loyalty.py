import asyncio
from contextlib import AsyncExitStack
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.business_time import BUSINESS_ZONE
from app.features.audit.model import AuditLog
from app.features.auth.model import AuthSession
from app.features.authorization.registry import (
    CUSTOMERS_VIEW,
    LOYALTY_EARN,
    LOYALTY_REVERSE,
    LOYALTY_TRANSACTIONS_VIEW,
    RoleName,
)
from app.features.customers.model import Customer
from app.features.loyalty import service
from app.features.loyalty.model import CustomerBranchBalance, LoyaltyTransaction
from app.features.loyalty.schema import MAX_BALANCE

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
ROOT = "/api/v1/my/loyalty"
SETTINGS = f"{ROOT}/settings"
PREVIEW = f"{ROOT}/earn/preview"
TRANSACTIONS = f"{ROOT}/transactions"
LOOKUP = f"{ROOT}/customer-lookup"
CUSTOMERS = "/api/v1/my/customers"
GRANTS = [CUSTOMERS_VIEW, LOYALTY_EARN, LOYALTY_REVERSE, LOYALTY_TRANSACTIONS_VIEW]


@pytest_asyncio.fixture
async def shop(browser, make_tenant, make_user, login):
    tenant = await make_tenant()
    merchant, branches = tenant
    owner_account = await make_user(
        "loyalty-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    employee_account = await make_user("loyalty-clerk", tenant=tenant)
    other_clerk = await make_user("loyalty-second", tenant=tenant, branch_index=1)
    async with AsyncExitStack() as stack:
        owner, employee, second = [
            await stack.enter_async_context(browser()) for _ in range(3)
        ]
        for client, account in (
            (owner, owner_account),
            (employee, employee_account),
            (second, other_clerk),
        ):
            assert (await login(client, account.username)).status_code == 200
        for account in (employee_account, other_clerk):
            response = await owner.put(
                f"/api/v1/my/employees/{account.id}/permissions",
                json={"permissions": GRANTS},
            )
            assert response.status_code == 200, response.text
        customer = await register(owner, branches[1].id, "+12025550143")
        yield SimpleNamespace(
            merchant=merchant,
            branch=str(branches[0].id),
            other_branch=str(branches[1].id),
            owner=owner,
            employee=employee,
            second=second,
            customer=customer,
            employee_account=employee_account,
        )


async def register(client, branch, phone, *, name="Test Loyalty Customer"):
    response = await client.post(
        CUSTOMERS,
        json={
            "full_name": name,
            "date_of_birth": "1990-02-28",
            "phone": phone,
            "registration_branch_id": str(branch),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def prepare(client, customer, *, branch=None, amount="20", manual_points=None):
    inputs = {"customer_id": customer, "purchase_amount": amount}
    if branch is not None:
        inputs["branch_id"] = branch
    if manual_points is not None:
        inputs["manual_points"] = manual_points
    response = await client.post(PREVIEW, json=inputs)
    assert response.status_code == 200, response.text
    preview = response.json()
    return preview, {
        **inputs,
        "idempotency_key": str(uuid4()),
        "settings_version": preview["settings_version"],
        "expected_balance_before": preview["balance_before"],
    }


async def earn(client, customer, **inputs):
    _, data = await prepare(client, customer, **inputs)
    response = await client.post(TRANSACTIONS, json=data)
    assert response.status_code == 201, response.text
    return response.json()


def reversal(original):
    return f"{TRANSACTIONS}/{original['id']}/reversals"


async def balance_and_count(factory, customer):
    async with factory() as db:
        balance = await db.scalar(
            select(Customer.points_balance).where(Customer.id == UUID(customer))
        )
        count = await db.scalar(select(func.count()).select_from(LoyaltyTransaction))
        return balance, count


async def test_employee_transaction_name_search_filters_before_paging_in_its_branch(
    shop,
):
    match = await earn(shop.employee, shop.customer)
    elsewhere = await earn(shop.second, shop.customer)
    distractor = await register(
        shop.owner, shop.branch, "+12025550187", name="Different Member"
    )
    newer = await earn(shop.employee, distractor)
    page = {"page_size": 1, "sort_direction": "desc", "include_customer_names": True}

    unfiltered = await shop.employee.get(TRANSACTIONS, params=page)
    assert unfiltered.status_code == 200, unfiltered.text
    assert unfiltered.json()["items"][0]["id"] == newer["id"]

    criteria = {**page, "customer_search": "loyalty cust", "include_summary": True}
    response = await shop.employee.get(TRANSACTIONS, params=criteria)
    assert response.status_code == 200, response.text
    filtered = response.json()
    assert filtered["total"] == 1
    [row] = filtered["items"]
    assert row["id"] == match["id"]
    assert row["customer_name"] == "Test Loyalty Customer"
    assert row["actor_name"] is None and row["branch_name"] is None
    assert int(filtered["summary"]["earned_points"]) == match["points_delta"]

    for transaction in (match, elsewhere, newer):
        result = await shop.employee.get(
            TRANSACTIONS, params={**criteria, "search": transaction["id"][:8]}
        )
        assert result.status_code == 200, result.text
        assert [entry["id"] for entry in result.json()["items"]] == (
            [match["id"]] if transaction == match else []
        )

    other_branch = await shop.employee.get(
        TRANSACTIONS, params={**criteria, "branch_id": shop.other_branch}
    )
    assert other_branch.status_code == 200 and other_branch.json()["items"] == []
    restricted = await shop.employee.get(
        TRANSACTIONS,
        params={**criteria, "actor_search": shop.employee_account.username},
    )
    assert restricted.status_code == 403


async def test_owner_customer_and_ledger_lists_use_scoped_filters_and_exact_totals(
    shop, browser, make_tenant, make_user, login
):
    first = await earn(shop.employee, shop.customer, amount="21")
    second = await earn(
        shop.owner, shop.customer, branch=shop.other_branch, amount="35"
    )
    undone = await shop.owner.post(
        reversal(first),
        json={
            "branch_id": shop.branch,
            "reason": "Training receipt corrected",
            "idempotency_key": str(uuid4()),
        },
    )
    assert undone.status_code == 201
    today = datetime.now(BUSINESS_ZONE).date()
    customers = await shop.owner.get(
        CUSTOMERS,
        params={
            "registration_branch_id": shop.other_branch,
            "search": "Loyalty Customer",
            "date_from": today.isoformat(),
            "date_to": today.isoformat(),
            "sort_by": "points_balance",
        },
    )
    assert customers.status_code == 200, customers.text
    (row,) = customers.json()["items"]
    assert (
        row["id"] == shop.customer
        and row["branch_name"]
        and row["points_balance"] == second["points_delta"]
    )
    by_employee = await shop.employee.get(CUSTOMERS)
    assert by_employee.json()["items"][0]["points_balance"] == 3
    assert (
        await shop.employee.get(CUSTOMERS, params={"sort_by": "points_balance"})
    ).status_code == 403
    detail = (
        await shop.owner.get(
            f"{CUSTOMERS}/{shop.customer}", params={"include_history": False}
        )
    ).json()
    assert detail["branch_names"][shop.other_branch]["name"] == row["branch_name"]
    assert detail["loyalty"]["history"]["items"] == []
    (matching_balance,) = [
        entry
        for entry in detail["loyalty"]["branch_balances"]
        if entry["branch_id"] == shop.other_branch
    ]
    assert matching_balance["points_balance"] == second["points_delta"]

    filtered = await shop.owner.get(
        TRANSACTIONS,
        params={
            "include_labels": True,
            "include_summary": True,
            "customer_search": "Loyalty",
            "search": first["id"][:8],
            "actor_search": shop.employee_account.username,
            "date_from": today.isoformat(),
            "date_to": today.isoformat(),
            "branch_id": shop.branch,
            "transaction_type": "EARN",
        },
    )
    assert filtered.status_code == 200, filtered.text
    (found,) = filtered.json()["items"]
    assert found["id"] == first["id"] and found["customer_name"] == row["full_name"]
    assert (
        found["actor_name"] == shop.employee_account.full_name and found["branch_name"]
    )
    assert filtered.json()["summary"] == {
        "program_type": "POINTS",
        "earned_points": 0,
        "redeemed_points": 0,
        "net_points": first["points_delta"],
        "recorded_purchases": [],
    }
    ledger = await shop.owner.get(
        TRANSACTIONS,
        params={
            "include_summary": True,
            "page_size": 1,
            "sort_by": "points_delta",
            "sort_direction": "asc",
        },
    )
    assert ledger.status_code == 200 and ledger.json()["total"] == 3
    assert ledger.json()["items"][0]["transaction_type"] == "REVERSAL"
    assert ledger.json()["summary"] == {
        "program_type": "POINTS",
        "earned_points": second["points_delta"],
        "redeemed_points": 0,
        "net_points": second["points_delta"],
        "recorded_purchases": [
            {"currency": second["currency"], "total_amount": "35.0000"}
        ],
    }
    assert (
        await shop.employee.get(TRANSACTIONS, params={"include_labels": True})
    ).status_code == 403
    assert (
        await shop.owner.get(
            TRANSACTIONS, params={"date_from": "2026-02-02", "date_to": "2026-02-01"}
        )
    ).status_code == 422
    trends = await shop.owner.get(
        "/api/v1/analytics/merchant/loyalty",
        params={
            "preset": "TODAY",
            "include_transaction_counts": True,
        },
    )
    assert trends.status_code == 200, trends.text
    assert trends.json()["transaction_counts"] == {"EARN": 2, "REVERSAL": 1}
    (reversal_series,) = [
        series
        for series in trends.json()["charts"]
        if series["metric"] == "transactions_reversal"
    ]
    assert sum(point["value"] for point in reversal_series["points"]) == 1
    tenant = await make_tenant("Other owners")
    outsider = await make_user(
        "outsider-checkout", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    async with browser() as client:
        assert (await login(client, outsider.username)).status_code == 200
        assert (await client.get(f"{CUSTOMERS}/{shop.customer}")).status_code == 404
        other = await client.get(
            TRANSACTIONS, params={"include_summary": True, "customer_id": shop.customer}
        )
        assert other.status_code == 200 and other.json()["total"] == 0
        assert (
            await client.get(
                "/api/v1/analytics/merchant/customers",
                params={"branch_id": shop.branch},
            )
        ).status_code == 404


async def test_session_expiry_while_waiting_for_the_customer_prevents_a_write(
    shop, factory, monkeypatch
):
    _, payload = await prepare(shop.employee, shop.customer)
    deadline = datetime.now(timezone.utc) + timedelta(seconds=2)
    async with factory.begin() as db:
        await db.execute(
            update(AuthSession)
            .where(AuthSession.user_id == shop.employee_account.id)
            .values(expires_at=deadline)
        )

    customer = service.scoped_customer
    entered = asyncio.Event()

    async def wait_at_customer_lock(db, *args, **kwargs):
        entered.set()
        await asyncio.sleep(
            max(0, (deadline - datetime.now(timezone.utc)).total_seconds()) + 0.05
        )
        return await customer(db, *args, **kwargs)

    monkeypatch.setattr(service, "scoped_customer", wait_at_customer_lock)
    response = await shop.employee.post(TRANSACTIONS, json=payload)
    assert entered.is_set()
    assert (
        response.status_code == 401
        and response.json()["code"] == "AUTHENTICATION_REQUIRED"
    )
    assert await balance_and_count(factory, shop.customer) == (0, 0)


async def seed_balance(factory, shop, points):
    # The existing overflow and insufficient-balance fixtures seed a synthetic total and its matching branch row.
    from sqlalchemy.dialects.postgresql import insert

    async with factory.begin() as db:
        await db.execute(
            text("UPDATE customers SET points_balance = :points WHERE id = :customer"),
            {"customer": UUID(shop.customer), "points": points},
        )
        statement = insert(CustomerBranchBalance).values(
            customer_id=UUID(shop.customer),
            branch_id=UUID(shop.branch),
            merchant_id=shop.merchant.id,
            points_balance=points,
        )
        await db.execute(
            statement.on_conflict_do_update(
                index_elements=[
                    CustomerBranchBalance.customer_id,
                    CustomerBranchBalance.branch_id,
                ],
                set_={"points_balance": statement.excluded.points_balance},
            )
        )


async def test_settings_preview_confirm_and_retry(shop, factory):
    defaults = (await shop.owner.get(SETTINGS)).json()
    assert (
        defaults["earning_mode"] == "PURCHASE_BASED"
        and defaults["rounding_mode"] == "FLOOR"
    )
    assert (
        Decimal(defaults["purchase_amount_per_rule"]) == 10
        and defaults["points_per_rule"] == 1
    )
    assert (
        defaults["currency"] == "ILS"
        and Decimal(defaults["minimum_purchase_amount"]) == 0
    )
    assert (
        defaults["version"] == 1 and defaults["maximum_points_per_transaction"] is None
    )
    before, request = await prepare(shop.employee, shop.customer, amount="25.50")
    assert (
        before["customer"]["id"] == shop.customer and before["branch_id"] == shop.branch
    )
    assert (
        before["balance_before"],
        before["calculated_points"],
        before["balance_after"],
    ) == (0, 2, 2)
    assert Decimal(before["purchase_amount"]) == Decimal("25.50") and (
        before["currency"],
        before["settings_version"],
    ) == ("ILS", 1)
    assert await balance_and_count(factory, shop.customer) == (0, 0)
    unchanged = await shop.owner.patch(
        SETTINGS, json={"purchase_amount_per_rule": "10.0"}
    )
    assert unchanged.json() == defaults
    assert (
        await shop.employee.post(TRANSACTIONS, json={**request, "points_delta": 100})
    ).status_code == 422
    assert (
        await shop.employee.post(TRANSACTIONS, json={**request, "manual_points": 100})
    ).status_code == 422
    assert (
        await shop.employee.post(
            TRANSACTIONS, json=request, headers={"Origin": "http://untrusted.invalid"}
        )
    ).status_code == 403
    _, stale_balance = await prepare(shop.second, shop.customer)
    result = await shop.employee.post(TRANSACTIONS, json=request)
    assert result.status_code == 201, result.text
    transaction = result.json()
    assert (
        transaction["points_delta"],
        transaction["balance_before"],
        transaction["balance_after"],
    ) == (2, 0, 2)
    assert UUID(transaction["actor_user_id"]) == shop.employee_account.id
    assert (await shop.second.post(TRANSACTIONS, json=stale_balance)).status_code == 409
    _, stale_settings = await prepare(shop.employee, shop.customer)
    edited = await shop.owner.patch(
        SETTINGS,
        json={
            "earning_mode": "MANUAL",
            "currency": "EUR",
            "maximum_points_per_transaction": 3,
        },
    )
    assert edited.status_code == 200 and edited.json()["version"] == 2
    assert (
        await shop.employee.post(TRANSACTIONS, json=stale_settings)
    ).status_code == 409
    identical = await shop.employee.post(
        TRANSACTIONS,
        json={**request, "branch_id": shop.branch, "purchase_amount": "25.5"},
    )
    assert identical.status_code == 201 and identical.json() == transaction
    assert (
        await shop.employee.post(
            TRANSACTIONS, json={**request, "purchase_amount": "25.6"}
        )
    ).status_code == 409
    assert (await shop.second.post(TRANSACTIONS, json=request)).status_code == 409
    manual = await earn(shop.employee, shop.customer, amount=None, manual_points=7)
    assert (
        manual["points_delta"] == 3
        and manual["currency"] == "EUR"
        and manual["purchase_amount"] is None
    )
    assert (
        transaction["settings_snapshot"]["version"] == 1
        and transaction["currency"] == "ILS"
    )
    assert await balance_and_count(factory, shop.customer) == (5, 2)
    async with factory() as db:
        events = (
            await db.scalars(select(AuditLog).where(AuditLog.action.like("loyalty.%")))
        ).all()
    (change,) = [
        event for event in events if event.action == "loyalty.settings_changed"
    ]
    assert (
        change.details["old"]["currency"] == "ILS"
        and change.details["new"]["currency"] == "EUR"
    )
    assert len([event for event in events if event.action == "loyalty.earn"]) == 2


async def test_reversal_idempotency_zero_points_and_insufficient_balance(shop, factory):
    original = await earn(shop.employee, shop.customer, amount="50")
    invalid = {"reason": "  \t", "idempotency_key": str(uuid4())}
    assert (
        await shop.employee.post(reversal(original), json=invalid)
    ).status_code == 422
    with_reason = {"reason": "Corrected purchase", "idempotency_key": str(uuid4())}
    await seed_balance(factory, shop, 4)
    insufficient = await shop.employee.post(reversal(original), json=with_reason)
    assert insufficient.status_code == 409 and "Insufficient" in insufficient.text
    assert await balance_and_count(factory, shop.customer) == (4, 1)
    await seed_balance(factory, shop, 5)
    result = await shop.employee.post(reversal(original), json=with_reason)
    assert result.status_code == 201, result.text
    reversed_entry = result.json()
    assert (
        reversed_entry["transaction_type"],
        reversed_entry["points_delta"],
        reversed_entry["balance_after"],
    ) == ("REVERSAL", -5, 0)
    assert reversed_entry["reversed_transaction_id"] == original["id"]
    assert reversed_entry["reversal_reason"] == with_reason["reason"]
    for key in ("currency", "purchase_amount", "settings_snapshot"):
        assert reversed_entry[key] == original[key]
    assert (
        await shop.employee.get(f"{TRANSACTIONS}/{original['id']}")
    ).json() == original
    assert (
        await shop.employee.post(reversal(original), json=with_reason)
    ).json() == reversed_entry
    assert (
        await shop.employee.post(
            reversal(original), json={**with_reason, "reason": "Different"}
        )
    ).status_code == 409
    another_key = {**with_reason, "idempotency_key": str(uuid4())}
    assert (
        await shop.employee.post(reversal(original), json=another_key)
    ).status_code == 409
    assert (
        await shop.employee.post(reversal(reversed_entry), json=another_key)
    ).status_code == 409
    zero = await earn(shop.employee, shop.customer, amount="1")
    assert zero["points_delta"] == 0
    assert (await shop.employee.post(reversal(zero), json=another_key)).json()[
        "points_delta"
    ] == 0
    assert await balance_and_count(factory, shop.customer) == (0, 4)


async def test_concurrent_confirmations_and_reversals(shop, factory):
    _, first = await prepare(shop.employee, shop.customer)
    _, second = await prepare(shop.second, shop.customer)
    responses = await asyncio.gather(
        shop.employee.post(TRANSACTIONS, json=first),
        shop.second.post(TRANSACTIONS, json=second),
    )
    assert sorted(response.status_code for response in responses) == [201, 409], [
        r.text for r in responses
    ]
    assert await balance_and_count(factory, shop.customer) == (2, 1)
    _, duplicate = await prepare(shop.employee, shop.customer)
    responses = await asyncio.gather(
        *(shop.employee.post(TRANSACTIONS, json=duplicate) for _ in range(2))
    )
    assert (
        all(r.status_code == 201 for r in responses)
        and responses[0].json() == responses[1].json()
    )
    original = responses[0].json()
    assert await balance_and_count(factory, shop.customer) == (4, 2)
    responses = await asyncio.gather(
        shop.employee.post(
            reversal(original),
            json={"reason": "duplicate", "idempotency_key": str(uuid4())},
        ),
        shop.owner.post(
            reversal(original),
            json={
                "reason": "duplicate",
                "idempotency_key": str(uuid4()),
                "branch_id": shop.other_branch,
            },
        ),
    )
    assert sorted(response.status_code for response in responses) == [201, 409], [
        r.text for r in responses
    ]
    assert await balance_and_count(factory, shop.customer) == (2, 3)


async def test_concurrent_key_reuse_across_customers(shop, factory):
    customer_two = await register(shop.owner, shop.branch, "+12025550144")
    _, first = await prepare(shop.employee, shop.customer)
    _, second = await prepare(shop.second, customer_two)
    second["idempotency_key"] = first["idempotency_key"]
    responses = await asyncio.gather(
        shop.employee.post(TRANSACTIONS, json=first),
        shop.second.post(TRANSACTIONS, json=second),
    )
    assert sorted(response.status_code for response in responses) == [201, 409], [
        r.text for r in responses
    ]
    first_balance, count = await balance_and_count(factory, shop.customer)
    second_balance, _ = await balance_and_count(factory, customer_two)
    assert count == 1 and sorted([first_balance, second_balance]) == [0, 2]


async def test_audit_failure_rolls_back_both_ledger_and_balance(
    shop, factory, monkeypatch
):
    _, data = await prepare(shop.employee, shop.customer)

    def fail(*args, **kwargs):
        raise RuntimeError("test audit interruption")

    with monkeypatch.context() as patch:
        patch.setattr(service, "record", fail)
        assert (await shop.employee.post(TRANSACTIONS, json=data)).status_code == 500
    assert await balance_and_count(factory, shop.customer) == (0, 0)
    success = await shop.employee.post(TRANSACTIONS, json=data)
    assert success.status_code == 201
    data = {"reason": "correction", "idempotency_key": str(uuid4())}
    with monkeypatch.context() as patch:
        patch.setattr(service, "record", fail)
        assert (
            await shop.employee.post(reversal(success.json()), json=data)
        ).status_code == 500
    assert await balance_and_count(factory, shop.customer) == (2, 1)
    assert (
        await shop.employee.post(reversal(success.json()), json=data)
    ).status_code == 201
    assert await balance_and_count(factory, shop.customer) == (0, 2)


async def test_ledger_guards_and_balance_boundary(shop, factory):
    await seed_balance(factory, shop, MAX_BALANCE - 1)
    assert (
        await shop.employee.post(
            PREVIEW, json={"customer_id": shop.customer, "purchase_amount": "20"}
        )
    ).status_code == 422
    original = await earn(shop.employee, shop.customer, amount="10")
    assert original["balance_before"] == str(MAX_BALANCE - 1)
    assert original["balance_after"] == str(MAX_BALANCE)
    with pytest.raises(
        DBAPIError,
        match="cannot truncate a table referenced in a foreign key constraint",
    ):
        async with factory.begin() as db:
            await db.execute(text("TRUNCATE loyalty_transactions"))
    for statement, error in (
        ("UPDATE loyalty_transactions SET points_delta = 0", "immutable"),
        ("DELETE FROM loyalty_transactions", "immutable"),
        (
            "TRUNCATE loyalty_transactions, loyalty_transaction_allocations, "
            "marketing_campaigns, marketing_campaign_recipients",
            "immutable",
        ),
        ("UPDATE customers SET points_balance = -1", "ck_customers_points_balance"),
        ("UPDATE customers SET loyalty_code = repeat('a', 32)", "codes are permanent"),
    ):
        with pytest.raises(IntegrityError, match=error):
            async with factory.begin() as db:
                await db.execute(text(statement))
    for transaction_type, delta, after, original_id, currency, error in (
        ("EARN", 1, 5, None, "ILS", "ck_loyalty_transactions_balance"),
        ("EARN", -1, 0, None, "ILS", "ck_loyalty_transactions_type"),
        ("REVERSAL", -1, 0, UUID(original["id"]), "USD", "Reversal must match"),
    ):
        with pytest.raises(IntegrityError, match=error):
            async with factory.begin() as db:
                await db.execute(
                    text("""
                    INSERT INTO loyalty_transactions (
                        id, merchant_id, branch_id, customer_id, actor_user_id, transaction_type, purchase_amount,
                        currency, points_delta, balance_before, balance_after, settings_snapshot,
                        reversed_transaction_id, reversal_reason, idempotency_key, request_hash
                    ) SELECT gen_random_uuid(), merchant_id, branch_id, customer_id, actor_user_id,
                             CAST(:type AS loyalty_transaction_type), purchase_amount, :currency, :delta, 1, :after,
                             settings_snapshot, CAST(:original_id AS uuid),
                             CASE WHEN CAST(:original_id AS uuid) IS NULL THEN NULL ELSE 'reason' END,
                             gen_random_uuid(), request_hash
                      FROM loyalty_transactions WHERE id = :id
                """),
                    {
                        "type": transaction_type,
                        "delta": delta,
                        "after": after,
                        "original_id": original_id,
                        "currency": currency,
                        "id": UUID(original["id"]),
                    },
                )
    assert await balance_and_count(factory, shop.customer) == (MAX_BALANCE, 1)


async def test_tenant_scope_opaque_lookup_and_independent_permissions(
    shop, browser, make_tenant, make_user, login, factory
):
    foreign_tenant = await make_tenant("Foreign merchant")
    foreign_merchant, foreign_branches = foreign_tenant
    foreign_owner = await make_user(
        "foreign-owner", role=RoleName.MERCHANT_OWNER, tenant=foreign_tenant
    )
    foreign_employee = await make_user("foreign-employee", tenant=foreign_tenant)
    async with browser() as owner, browser() as employee, browser() as anonymous:
        assert (await login(owner, foreign_owner.username)).status_code == 200
        assert (await login(employee, foreign_employee.username)).status_code == 200
        assert (
            await owner.put(
                f"/api/v1/my/employees/{foreign_employee.id}/permissions",
                json={"permissions": GRANTS},
            )
        ).status_code == 200
        foreign_customer = await register(owner, foreign_branches[0].id, "+12025550143")
        foreign = await earn(employee, foreign_customer)
        local = await earn(shop.employee, shop.customer)
        code = (await shop.owner.get(f"{CUSTOMERS}/{shop.customer}")).json()[
            "loyalty_code"
        ]
        foreign_code = (await owner.get(f"{CUSTOMERS}/{foreign_customer}")).json()[
            "loyalty_code"
        ]
        assert code != foreign_code and len(code) == 32 and int(code, 16) >= 0
        assert (
            await anonymous.post(LOOKUP, json={"loyalty_code": code})
        ).status_code == 401
        assert (await shop.employee.post(LOOKUP, json={"loyalty_code": code})).json()[
            "id"
        ] == shop.customer
        assert (
            await shop.employee.post(LOOKUP, json={"loyalty_code": foreign_code})
        ).status_code == 404
        assert (
            await employee.post(LOOKUP, json={"loyalty_code": code})
        ).status_code == 404
        assert (await shop.employee.get(f"{CUSTOMERS}?search=Test%20Loyalty")).json()[
            "total"
        ] == 1
        search = await shop.employee.get(CUSTOMERS, params={"search": "+12025550143"})
        assert search.json()["items"][0]["id"] == shop.customer
        assert (
            await shop.employee.post(
                PREVIEW, json={"customer_id": foreign_customer, "purchase_amount": 30}
            )
        ).status_code == 404
        assert (
            await shop.owner.post(
                PREVIEW,
                json={
                    "customer_id": shop.customer,
                    "purchase_amount": 30,
                    "branch_id": str(foreign_branches[0].id),
                },
            )
        ).status_code == 404
        _, confirm = await prepare(shop.employee, shop.customer)
        assert (
            await shop.employee.post(
                TRANSACTIONS, json={**confirm, "customer_id": foreign_customer}
            )
        ).status_code == 404
        assert (
            await shop.employee.post(
                TRANSACTIONS, json={**confirm, "branch_id": shop.other_branch}
            )
        ).status_code == 403
        assert (
            await shop.owner.get(f"{TRANSACTIONS}/{foreign['id']}")
        ).status_code == 404
        assert (
            await shop.second.get(f"{TRANSACTIONS}/{local['id']}")
        ).status_code == 404
        assert (
            await shop.employee.get(
                TRANSACTIONS, params={"customer_id": foreign_customer}
            )
        ).json()["total"] == 0
        assert (
            await shop.second.get(TRANSACTIONS, params={"branch_id": shop.branch})
        ).json()["total"] == 0
        reason = {"reason": "Correction", "idempotency_key": str(uuid4())}
        assert (await shop.second.post(reversal(local), json=reason)).status_code == 404
        assert (
            await shop.employee.post(reversal(foreign), json=reason)
        ).status_code == 404
        employee_settings = await shop.employee.get(SETTINGS)
        assert employee_settings.status_code == 200
        assert employee_settings.json() == (await shop.owner.get(SETTINGS)).json()
        assert (
            await shop.employee.patch(SETTINGS, json={"currency": "EUR"})
        ).status_code == 403
        assert (
            await shop.owner.get(
                f"/api/v1/merchants/{foreign_merchant.id}/loyalty/settings"
            )
        ).status_code == 403

    grants_url = f"/api/v1/my/employees/{shop.employee_account.id}/permissions"
    assert (
        await shop.owner.put(grants_url, json={"permissions": [CUSTOMERS_VIEW]})
    ).status_code == 200
    details = (await shop.employee.get(f"{CUSTOMERS}/{shop.customer}")).json()
    assert details["loyalty"] is details["loyalty_code"] is None
    assert (
        await shop.employee.post(LOOKUP, json={"loyalty_code": code})
    ).status_code == 403
    assert (
        await shop.employee.post(
            PREVIEW, json={"customer_id": shop.customer, "purchase_amount": 30}
        )
    ).status_code == 403
    assert (await shop.employee.post(TRANSACTIONS, json=confirm)).status_code == 403
    assert (await shop.employee.get(TRANSACTIONS)).status_code == 403
    assert (await shop.employee.post(reversal(local), json=reason)).status_code == 403
    assert (
        await shop.owner.put(
            grants_url, json={"permissions": [LOYALTY_TRANSACTIONS_VIEW]}
        )
    ).status_code == 200
    assert (await shop.employee.get(TRANSACTIONS)).json()["total"] == 1
    assert (await shop.employee.get(f"{CUSTOMERS}/{shop.customer}")).status_code == 403
    assert (
        await shop.owner.put(grants_url, json={"permissions": [LOYALTY_REVERSE]})
    ).status_code == 200
    assert (await shop.employee.get(TRANSACTIONS)).status_code == 403
    assert (await shop.employee.post(reversal(local), json=reason)).status_code == 201

    # Raw inserts still cannot combine a local merchant with a foreign branch or customer.
    for column, foreign_id in (
        ("branch_id", foreign_branches[0].id),
        ("customer_id", UUID(foreign_customer)),
    ):
        values = {
            "branch_id": "branch_id",
            "customer_id": "customer_id",
            column: ":foreign_id",
        }
        with pytest.raises(
            IntegrityError,
            match=rf"fk_loyalty_transactions_{column.removesuffix('_id')}",
        ):
            async with factory.begin() as db:
                await db.execute(
                    text(f"""
                    INSERT INTO loyalty_transactions (
                        id, merchant_id, branch_id, customer_id, actor_user_id, transaction_type, currency,
                        points_delta, balance_before, balance_after, settings_snapshot, idempotency_key, request_hash
                    ) SELECT gen_random_uuid(), merchant_id, {values["branch_id"]}, {values["customer_id"]},
                             actor_user_id, transaction_type, currency, points_delta, balance_before, balance_after,
                             settings_snapshot, gen_random_uuid(), request_hash
                      FROM loyalty_transactions WHERE id = :id
                """),
                    {"foreign_id": foreign_id, "id": UUID(local["id"])},
                )


async def test_statistics_scoped_history_and_audited_platform_reads(
    shop, factory, browser, make_user, login
):
    zero = await earn(shop.employee, shop.customer, amount="1")
    purchase = await earn(shop.employee, shop.customer, amount="20")
    latest_ils = await earn(shop.employee, shop.customer, amount="45")
    assert (
        await shop.owner.patch(
            SETTINGS,
            json={
                "earning_mode": "VISIT_BASED",
                "currency": "USD",
                "points_per_rule": 5,
            },
        )
    ).status_code == 200
    missing = await earn(shop.second, shop.customer, amount=None)
    usd = await earn(shop.second, shop.customer, amount="15.2575")
    another_usd = await earn(shop.second, shop.customer, amount="11.0000")
    reason = {
        "reason": "Correction from another branch",
        "idempotency_key": str(uuid4()),
        "branch_id": shop.branch,
    }
    reversed_usd = await shop.owner.post(reversal(another_usd), json=reason)
    assert reversed_usd.status_code == 201
    reason = {**reason, "idempotency_key": str(uuid4())}
    assert (await shop.owner.post(reversal(purchase), json=reason)).status_code == 201

    owner_detail = (
        await shop.owner.get(f"{CUSTOMERS}/{shop.customer}?history_page_size=2")
    ).json()["loyalty"]
    assert (
        owner_detail["points_balance"]
        == 14
        == owner_detail["total_effective_earned_points"]
    )
    assert owner_detail["total_visits"] == 4
    assert owner_detail["last_visit_at"] == usd["created_at"]
    assert set(owner_detail["visited_branch_ids"]) == {shop.branch, shop.other_branch}
    assert (
        owner_detail["history"]["total"] == 8
        and len(owner_detail["history"]["items"]) == 2
    )
    totals = {item["currency"]: item for item in owner_detail["purchases_by_currency"]}
    assert (
        totals["ILS"]["purchase_count"] == 2
        and Decimal(totals["ILS"]["total_amount"]) == 46
    )
    assert Decimal(totals["ILS"]["average_amount"]) == 23
    assert totals["USD"]["purchase_count"] == 1 and Decimal(
        totals["USD"]["total_amount"]
    ) == Decimal("15.2575")
    assert Decimal(totals["USD"]["average_amount"]) == Decimal("15.2575")

    employee_detail = (await shop.employee.get(f"{CUSTOMERS}/{shop.customer}")).json()[
        "loyalty"
    ]
    assert (
        employee_detail["points_balance"] == 14
        and employee_detail["total_effective_earned_points"] == 4
    )
    assert (
        employee_detail["total_visits"] == 2
        and employee_detail["last_visit_at"] == latest_ils["created_at"]
    )
    assert (
        employee_detail["visited_branch_ids"] == [shop.branch]
        and employee_detail["history"]["total"] == 4
    )
    second_detail = (await shop.second.get(f"{CUSTOMERS}/{shop.customer}")).json()[
        "loyalty"
    ]
    assert second_detail["total_visits"] == 2 and second_detail["history"]["total"] == 3
    hidden = reversed_usd.json()["id"]
    assert (await shop.employee.get(f"{TRANSACTIONS}/{hidden}")).status_code == 404
    assert (await shop.second.get(f"{TRANSACTIONS}/{hidden}")).status_code == 404
    filters = {
        "transaction_type": "EARN",
        "branch_id": shop.branch,
        "sort_by": "points_delta",
        "sort_direction": "asc",
    }
    listing = (await shop.owner.get(TRANSACTIONS, params=filters)).json()
    assert [entry["id"] for entry in listing["items"]] == [
        zero["id"],
        purchase["id"],
        latest_ils["id"],
    ]
    date_filters = {
        "created_from": missing["created_at"],
        "created_before": another_usd["created_at"],
        "page_size": 1,
    }
    listing = (await shop.owner.get(TRANSACTIONS, params=date_filters)).json()
    assert listing["total"] == 2 and listing["items"][0]["id"] == usd["id"]
    assert (
        await shop.owner.get(TRANSACTIONS, params={"page_size": 101})
    ).status_code == 422
    assert (
        await shop.owner.get(TRANSACTIONS, params={"sort_by": "currency;DELETE"})
    ).status_code == 422
    assert (
        await shop.owner.get(
            TRANSACTIONS,
            params={
                "created_from": usd["created_at"],
                "created_before": missing["created_at"],
            },
        )
    ).status_code == 422

    admin = await make_user("loyalty-support", role=RoleName.SUPER_ADMIN)
    prefix = f"/api/v1/merchants/{shop.merchant.id}"
    async with browser() as support:
        assert (await login(support, admin.username)).status_code == 200
        assert (await support.get(f"{prefix}/loyalty/settings")).json()[
            "currency"
        ] == "USD"
        assert (await support.get(f"{prefix}/loyalty/statistics")).json()[
            "total_visits"
        ] == 4
        assert (await support.get(f"{prefix}/loyalty/transactions")).json()[
            "total"
        ] == 8
        assert (
            await support.get(f"{prefix}/loyalty/transactions/{hidden}")
        ).status_code == 200
        supported = (
            await support.get(f"{prefix}/customers/{shop.customer}?history_page_size=2")
        ).json()
        assert (
            supported["loyalty"] == owner_detail and supported["loyalty_code"] is None
        )
        assert (
            await support.patch(SETTINGS, json={"currency": "EUR"})
        ).status_code == 403
        assert (
            await support.post(PREVIEW, json={"customer_id": shop.customer})
        ).status_code == 403
        assert (await support.post(reversal(zero), json=reason)).status_code == 403
        assert (
            await support.get(f"/api/v1/merchants/{uuid4()}/loyalty/statistics")
        ).status_code == 404
    async with factory() as db:
        audit = (
            await db.scalars(select(AuditLog).where(AuditLog.actor_user_id == admin.id))
        ).all()
    assert {event.action for event in audit} == {
        "loyalty.support_settings",
        "loyalty.support_statistics",
        "loyalty.support_history",
        "loyalty.support_transaction",
        "customer.support_view",
    }
    assert all(
        event.merchant_id == shop.merchant.id
        and not {"loyalty_code", "phone"} & event.details.keys()
        for event in audit
    )


@pytest.mark.parametrize(
    "scope", ["customer", "employee", "branch", "merchant", "permission"]
)
async def test_confirm_revalidates_scope_during_a_concurrent_change(
    shop, factory, browser, make_user, login, monkeypatch, scope
):
    _, data = await prepare(shop.employee, shop.customer)
    code = (await shop.owner.get(f"{CUSTOMERS}/{shop.customer}")).json()["loyalty_code"]
    checked = asyncio.Event()
    changed = asyncio.Event()
    lock = service.lock_staff_scope

    async def delay_lock(db, actor, permission, **options):
        checked.set()
        await asyncio.wait_for(changed.wait(), 5)
        return await lock(db, actor, permission, **options)

    monkeypatch.setattr(service, "lock_staff_scope", delay_lock)
    prefix = f"/api/v1/merchants/{shop.merchant.id}"
    employee = f"/api/v1/my/employees/{shop.employee_account.id}"
    ensure = {
        "customer": (f"{CUSTOMERS}/{shop.customer}/status", 404),
        "employee": (f"{employee}/status", 401),
        "branch": (f"{prefix}/branches/{shop.branch}/status", 401),
        "merchant": (f"{prefix}/status", 401),
        "permission": (f"{employee}/permissions", 403),
    }
    admin = await make_user("status-admin", role=RoleName.SUPER_ADMIN)
    async with browser() as platform:
        assert (await login(platform, admin.username)).status_code == 200
        confirmation = asyncio.create_task(shop.employee.post(TRANSACTIONS, json=data))
        try:
            await asyncio.wait_for(checked.wait(), 5)
            path, expected = ensure[scope]
            data = (
                {"permissions": [CUSTOMERS_VIEW]}
                if scope == "permission"
                else {"is_active": False}
            )
            editor = platform if scope in {"branch", "merchant"} else shop.owner
            assert (await editor.put(path, json=data)).status_code == 200
        finally:
            changed.set()
            result = await confirmation
        assert result.status_code == expected, result.text
    assert (
        await shop.employee.post(LOOKUP, json={"loyalty_code": code})
    ).status_code == expected
    assert await balance_and_count(factory, shop.customer) == (0, 0)


async def test_settings_writer_waits_for_earning_and_stales_other_previews(
    shop, monkeypatch
):
    _, data = await prepare(shop.employee, shop.customer)
    second_customer = await register(shop.owner, shop.branch, "+12025550144")
    _, stale = await prepare(shop.second, second_customer)
    acquired = asyncio.Event()
    writer_arrived = asyncio.Event()
    release = asyncio.Event()
    settings = service.get_settings

    async def pause_after_settings_read(
        db, merchant_id, *, lock=False, update_lock=False
    ):
        if update_lock:
            writer_arrived.set()
        result = await settings(db, merchant_id, lock=lock, update_lock=update_lock)
        if lock and not update_lock:
            acquired.set()
            await asyncio.wait_for(release.wait(), 5)
        return result

    monkeypatch.setattr(service, "get_settings", pause_after_settings_read)
    async with asyncio.TaskGroup() as pending:
        earning = pending.create_task(shop.employee.post(TRANSACTIONS, json=data))
        await asyncio.wait_for(acquired.wait(), 5)
        updating = pending.create_task(
            shop.owner.patch(SETTINGS, json={"points_per_rule": 3})
        )
        try:
            await asyncio.wait_for(writer_arrived.wait(), 5)
            assert not updating.done()
        finally:
            release.set()
    assert (
        earning.result().status_code == 201
        and earning.result().json()["settings_snapshot"]["version"] == 1
    )
    assert (
        updating.result().status_code == 200
        and updating.result().json()["version"] == 2
    )
    assert (await shop.second.post(TRANSACTIONS, json=stale)).status_code == 409
    assert (await earn(shop.second, second_customer))["points_delta"] == 6


async def test_branch_reassignment_keeps_history_and_revokes_old_session(shop, login):
    original = await earn(shop.employee, shop.customer)
    update = await shop.owner.put(
        f"/api/v1/my/employees/{shop.employee_account.id}/branch",
        json={"branch_id": shop.other_branch},
    )
    assert update.status_code == 200
    assert (await shop.employee.get(TRANSACTIONS)).status_code == 401
    assert (
        await login(shop.employee, shop.employee_account.username)
    ).status_code == 200
    assert (
        await shop.employee.get(f"{TRANSACTIONS}/{original['id']}")
    ).status_code == 404
    assert (await shop.owner.get(f"{TRANSACTIONS}/{original['id']}")).json() == original
    assert (await earn(shop.employee, shop.customer))["branch_id"] == shop.other_branch


async def test_inactive_customer_blocks_earning_and_allows_authorized_reversal(
    shop, factory
):
    _, data = await prepare(shop.employee, shop.customer)
    original = await shop.employee.post(TRANSACTIONS, json=data)
    assert original.status_code == 201
    status = await shop.owner.put(
        f"{CUSTOMERS}/{shop.customer}/status", json={"is_active": False}
    )
    assert status.status_code == 200
    assert (await shop.employee.post(TRANSACTIONS, json=data)).status_code == 404
    reason = {"reason": "Correct a recorded purchase", "idempotency_key": str(uuid4())}
    assert (
        await shop.employee.post(reversal(original.json()), json=reason)
    ).status_code == 201
    assert await balance_and_count(factory, shop.customer) == (0, 2)


async def test_lookup_rate_limit_uses_authenticated_actor(shop, redis):
    from app.core.redis import _COUNTER_PREFIX
    from app.core.security import scoped_digest

    identifier = scoped_digest(
        "loyalty/rate-key/v1", str(shop.employee_account.id).encode()
    ).hex()
    await redis.set(f"{_COUNTER_PREFIX}:loyalty_lookup:{identifier}", 60, ex=60)
    code = (await shop.owner.get(f"{CUSTOMERS}/{shop.customer}")).json()["loyalty_code"]
    limited = await shop.employee.post(LOOKUP, json={"loyalty_code": code})
    assert limited.status_code == 429 and int(limited.headers["Retry-After"]) > 0
    assert (
        await shop.second.post(LOOKUP, json={"loyalty_code": code})
    ).status_code == 200

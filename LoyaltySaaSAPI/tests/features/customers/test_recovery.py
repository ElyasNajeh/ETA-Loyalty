import asyncio
from datetime import timedelta
from secrets import token_urlsafe
from uuid import UUID

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError

from app.core.security import hash_token
from app.features.audit.model import AuditLog
from app.features.authorization.registry import RoleName
from app.features.customers import rate_limit, recovery, service
from app.features.customers.model import Customer, CustomerRecoveryToken
from app.features.customers.proof import PROOF_COOKIE, resolve_customer_proof

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
STAFF = "/api/v1/my/customers"
CONSUME = "/api/v1/public/customers/recovery/consume"


async def register(client, branch_id, phone="0599123456"):
    response = await client.post(
        STAFF,
        json={
            "full_name": "Recovery Customer",
            "date_of_birth": "1990-02-28",
            "phone": phone,
            "registration_branch_id": str(branch_id),
        },
    )
    assert response.status_code == 201, response.text
    return f"{STAFF}/{response.json()['id']}", UUID(response.json()["id"])


async def issue(client, customer_path):
    response = await client.post(
        f"{customer_path}/recovery-links", json={"identity_verified": True}
    )
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    url = response.json()["recovery_url"]
    assert "/recover#token=" in url
    return url.split("#token=")[1]


async def test_recovery_reissue_expiration_concurrent_use_and_replay(
    browser, factory, make_tenant, make_user, login, monkeypatch
):
    tenant, other = await make_tenant(), await make_tenant()
    merchant, branches = tenant
    foreign, _ = other
    owner = await make_user("owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    async with browser() as staff, browser() as first, browser() as second:
        assert (await login(staff, "owner")).status_code == 200
        path, customer_id = await register(staff, branches[0].id)
        expired = await issue(staff, path)
        async with factory.begin() as db:
            await db.execute(
                update(CustomerRecoveryToken)
                .where(CustomerRecoveryToken.token_hash == hash_token(expired))
                .values(
                    created_at=func.now() - timedelta(hours=2),
                    expires_at=func.now() - timedelta(hours=1),
                )
            )
        assert (await first.post(CONSUME, json={"token": expired})).status_code == 401
        replaced = await issue(staff, path)
        from app.features.customers import recovery

        encoded = []
        original = recovery.qr_data_uri

        def capture(url):
            encoded.append(url)
            return original(url)

        monkeypatch.setattr(recovery, "qr_data_uri", capture)
        issued = await staff.post(
            f"{path}/recovery-links", json={"identity_verified": True}
        )
        assert issued.status_code == 201, issued.text
        assert "no-store" in issued.headers["cache-control"]
        link = issued.json()
        assert encoded == [link["recovery_url"]]
        assert link["qr_code_data_uri"].startswith("data:image/png;base64,")
        valid = link["recovery_url"].split("#token=")[1]
        assert (await first.post(CONSUME, json={"token": replaced})).status_code == 401
        assert (
            await first.post(
                CONSUME, json={"token": valid, "merchant_id": str(foreign.id)}
            )
        ).status_code == 422
        outcomes = await asyncio.gather(
            *[device.post(CONSUME, json={"token": valid}) for device in (first, second)]
        )
        assert sorted(response.status_code for response in outcomes) == [204, 401]
        success = next(response for response in outcomes if response.status_code == 204)
        assert success.content == b"" and "HttpOnly" in success.headers["set-cookie"]
        assert (await second.post(CONSUME, json={"token": valid})).status_code == 401
        async with factory() as db:
            assert (
                await resolve_customer_proof(
                    db, success.cookies[PROOF_COOKIE], merchant.id
                )
                == customer_id
            )
            assert (
                await resolve_customer_proof(
                    db, success.cookies[PROOF_COOKIE], foreign.id
                )
                is None
            )
            events = list(
                await db.scalars(
                    select(AuditLog).where(AuditLog.entity_id == customer_id)
                )
            )
            stored = list(
                await db.scalars(
                    select(CustomerRecoveryToken).where(
                        CustomerRecoveryToken.customer_id == customer_id
                    )
                )
            )
        assert {row.token_hash for row in stored} == {
            hash_token(token) for token in (expired, replaced, valid)
        }
        assert sum(row.used_at is not None for row in stored) == 1
        assert sum(row.revoked_at is not None for row in stored) == 2
        consumed = next(
            event for event in events if event.action == "customer.recovery_consumed"
        )
        assert consumed.actor_user_id is None and consumed.details["issued_by"] == str(
            owner.id
        )
        assert any(
            event.action == "customer.recovery_revoked"
            and event.actor_user_id == owner.id
            for event in events
        )
        assert not any(
            token in str(event.details)
            for token in (expired, replaced, valid)
            for event in events
        )


async def test_phone_change_and_deactivation_revoke_tokens_with_protected_audit(
    browser, factory, make_tenant, make_user, login
):
    tenant = await make_tenant()
    merchant, branches = tenant
    owner = await make_user("owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    async with browser() as staff, browser() as public:
        assert (await login(staff, "owner")).status_code == 200
        path, customer_id = await register(staff, branches[0].id)
        await register(staff, branches[1].id, "+12025550143")
        original_token = await issue(staff, path)
        assert (
            await staff.patch(path, json={"phone": "+1 202-555-0143"})
        ).status_code == 409
        changed = await staff.patch(path, json={"phone": "0598 123 456"})
        assert changed.status_code == 200
        assert changed.json()["id"] == str(customer_id) and changed.json()[
            "registration_branch_id"
        ] == str(branches[0].id)
        assert (
            await public.post(CONSUME, json={"token": original_token})
        ).status_code == 401
        before_deactivation = await issue(staff, path)
        assert (await staff.put(f"{path}/status", json={"is_active": False})).json()[
            "is_active"
        ] is False
        assert (
            await staff.post(f"{path}/recovery-links", json={"identity_verified": True})
        ).status_code == 404
        assert (await staff.get(path)).status_code == 200
        assert (await staff.put(f"{path}/status", json={"is_active": True})).json()[
            "is_active"
        ] is True
        assert (
            await public.post(CONSUME, json={"token": before_deactivation})
        ).status_code == 401
        assert (
            await public.post(CONSUME, json={"token": await issue(staff, path)})
        ).status_code == 204
    async with factory() as db:
        event = await db.scalar(
            select(AuditLog).where(AuditLog.action == "customer.phone_changed")
        )
        assert event.details == {}
        assert (
            event.actor_user_id == owner.id
            and event.merchant_id == merchant.id
            and event.entity_id == customer_id
        )
        assert event.created_at.tzinfo is not None
    for operation in (
        "UPDATE audit_logs SET action = 'tampered'",
        "DELETE FROM audit_logs",
        "TRUNCATE audit_logs",
    ):
        with pytest.raises(IntegrityError, match="Audit events are append-only"):
            async with factory.begin() as db:
                await db.execute(text(operation))


async def test_phone_change_audit_failure_rolls_back_revocation_and_phone(
    browser, factory, make_tenant, make_user, login, monkeypatch
):
    tenant = await make_tenant()
    _, branches = tenant
    await make_user("owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    async with browser() as staff:
        assert (await login(staff, "owner")).status_code == 200
        path, customer_id = await register(staff, branches[0].id)
        token = await issue(staff, path)
        original_audit = service.audit_customer

        def fail_phone_audit(*args, **kwargs):
            original_audit(*args, **kwargs)
            if args[2] == "phone_changed":
                raise RuntimeError("synthetic audit failure")

        monkeypatch.setattr(service, "audit_customer", fail_phone_audit)
        response = await staff.patch(path, json={"phone": "0598123456"})
        assert response.status_code == 500
        assert "synthetic" not in response.text and "0598" not in response.text
    async with factory() as db:
        customer = await db.get(Customer, customer_id)
        assert customer.phone == "+970599123456"
        row = await db.scalar(
            select(CustomerRecoveryToken).where(
                CustomerRecoveryToken.token_hash == hash_token(token)
            )
        )
        assert row.revoked_at is None
        assert not await db.scalar(
            select(AuditLog.id).where(AuditLog.action == "customer.phone_changed")
        )


async def test_deactivation_winning_customer_lock_blocks_redemption(
    browser, make_tenant, make_user, login, monkeypatch
):
    tenant = await make_tenant()
    _, branches = tenant
    await make_user("owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    changing, redeeming, proceed = asyncio.Event(), asyncio.Event(), asyncio.Event()
    real_revoke, real_scope = service.revoke_recovery_tokens, recovery.scoped_customer

    async def pause_status(*args, **kwargs):
        changing.set()
        await proceed.wait()
        await real_revoke(*args, **kwargs)

    async def observe_redeem(*args, **kwargs):
        redeeming.set()
        return await real_scope(*args, **kwargs)

    async with browser() as owner, browser() as customer:
        assert (await login(owner, "owner")).status_code == 200
        path, _ = await register(owner, branches[0].id)
        token = await issue(owner, path)
        monkeypatch.setattr(service, "revoke_recovery_tokens", pause_status)
        monkeypatch.setattr(recovery, "scoped_customer", observe_redeem)
        async with asyncio.TaskGroup() as tasks:
            disabled = tasks.create_task(
                owner.put(f"{path}/status", json={"is_active": False})
            )
            try:
                await asyncio.wait_for(changing.wait(), timeout=5)
                redeem = tasks.create_task(
                    customer.post(CONSUME, json={"token": token})
                )
                await asyncio.wait_for(redeeming.wait(), timeout=5)
                assert not redeem.done()
            finally:
                proceed.set()
        assert disabled.result().status_code == 200
        assert redeem.result().status_code == 401


async def test_recovery_rate_limit_and_inactive_merchant(
    browser, make_tenant, make_user, login, monkeypatch
):
    tenant = await make_tenant()
    merchant, branches = tenant
    await make_user("owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    await make_user("platform", role=RoleName.SUPER_ADMIN)
    monkeypatch.setitem(rate_limit._PUBLIC_LIMITS, "recovery_consume", 2)
    async with browser() as owner, browser() as admin, browser() as public:
        assert (await login(owner, "owner")).status_code == 200
        assert (await login(admin, "platform")).status_code == 200
        path, _ = await register(owner, branches[0].id)
        token = await issue(owner, path)
        assert (
            await admin.put(
                f"/api/v1/merchants/{merchant.id}/status", json={"is_active": False}
            )
        ).status_code == 200
        assert (await public.post(CONSUME, json={"token": token})).status_code == 401
        assert (await owner.get(path)).status_code == 401
        guessed = await public.post(CONSUME, json={"token": token_urlsafe(32)})
        assert guessed.status_code == 401
        assert (
            await public.post(CONSUME, json={"token": token_urlsafe(32)})
        ).status_code == 429


async def test_separate_country_identities_search_lookup_and_recovery(
    browser, make_tenant, make_user, login
):
    tenant = await make_tenant()
    _, branches = tenant
    await make_user("owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    async with browser() as staff, browser() as device:
        assert (await login(staff, "owner")).status_code == 200
        _, palestinian = await register(staff, branches[0].id)
        path, israeli = await register(staff, branches[0].id, "٠٠٩٧٢ ٥٩-٩١٢-٣٤٥٦")
        assert palestinian != israeli
        for form, expected in (
            ("0599123456", palestinian),
            ("+972 59 912 3456", israeli),
        ):
            listing = await staff.get(STAFF, params={"search": form})
            assert [row["id"] for row in listing.json()["items"]] == [str(expected)]
            lookup = await staff.post(
                "/api/v1/my/loyalty/customer-lookup", json={"phone": form}
            )
            assert lookup.status_code == 200
            assert lookup.json()["id"] == str(expected)
        duplicate = await staff.post(
            STAFF,
            json={
                "full_name": "Duplicate",
                "phone": "+972599123456",
                "registration_branch_id": str(branches[0].id),
            },
        )
        assert duplicate.status_code == 409
        token = await issue(staff, path)
        assert (await device.post(CONSUME, json={"token": token})).status_code == 204
        card = await device.get("/api/v1/public/customers/wallet-session")
        assert card.status_code == 200
        assert "date_of_birth" not in card.json()
        assert "phone" not in card.json()

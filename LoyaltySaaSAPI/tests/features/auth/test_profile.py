import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.features.audit.model import AuditLog
from app.features.auth import email_change
from app.features.auth.model import EmailChangeChallenge
from app.features.authorization.registry import RoleName

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
ME = "/api/v1/auth/me"
PASSWORD = "initial test password"
VERIFY = f"{ME}/email-verification"


@pytest.fixture
def mail(monkeypatch):
    sent = {}

    async def send(client, email, code, language):
        sent[email] = code
        return "accepted"

    monkeypatch.setattr(email_change.brevo, "configured", lambda: True)
    monkeypatch.setattr(email_change.brevo, "send_code", send)
    monkeypatch.setattr(email_change, "randbelow", lambda upper: 42)
    return sent


async def start(client, email):
    response = await client.post(VERIFY, json={"email": email, "language": "en"})
    assert response.status_code == 202, response.text
    return response.json()["challenge_id"]


async def check_code(client, email, challenge_id, code):
    return await client.post(
        f"{VERIFY}/verify",
        json={"email": email, "challenge_id": challenge_id, "code": code},
    )


async def proof(client, mail, email):
    challenge_id = await start(client, email)
    assert (
        await check_code(client, email, challenge_id, mail[email])
    ).status_code == 200
    return challenge_id


def replacement(username="updated-account", **fields):
    return {
        "username": username,
        "full_name": "Updated account",
        "email": f"{username}@example.com",
        "current_password": PASSWORD,
        **fields,
    }


@pytest.mark.parametrize("role", list(RoleName))
async def test_profile_updates_identity_and_preserves_session(
    browser, make_user, login, factory, role, mail
):
    user = await make_user("first-account", role=role)
    username = user.username if role == RoleName.EMPLOYEE else "updated-account"
    async with browser() as client, browser() as next_client:
        expected = (await login(client, user.username)).json()
        verified = await proof(client, mail, "updated@example.com")
        response = await client.patch(
            ME,
            json=replacement(
                username=username,
                email="Updated@Example.com",
                email_verification_id=verified,
            ),
        )
        assert response.status_code == 200, response.text
        actual = response.json()
        assert actual["username"] == username
        assert actual["full_name"] == "Updated account"
        assert actual["email"] == "updated@example.com"
        for field in (
            "id",
            "role",
            "merchant_id",
            "branch_id",
            "is_active",
            "permissions",
        ):
            assert actual[field] == expected[field]
        assert (await client.get(ME)).json() == actual
        if role != RoleName.EMPLOYEE:
            assert (await login(next_client, user.username)).status_code == 401
        assert (await login(next_client, f" {username.upper()} ")).status_code == 200
    async with factory() as db:
        audit = await db.scalar(
            select(AuditLog).where(
                AuditLog.entity_id == user.id,
                AuditLog.action == "account.profile_updated",
            )
        )
        fields = {"email", "full_name"}
        if role != RoleName.EMPLOYEE:
            fields.add("username")
        assert audit is not None and set(audit.details["fields"]) == fields


async def test_profile_rejects_wrong_password_conflicts_and_protected_fields(
    browser, make_user, login, mail
):
    user = await make_user("own-account", role=RoleName.SUPER_ADMIN)
    other = await make_user("other-account", role=RoleName.SUPER_ADMIN)
    async with browser() as client:
        assert (await client.patch(ME, json=replacement())).status_code == 401
        original = (await login(client, user.username)).json()
        for key, value in (
            ("user_id", str(other.id)),
            ("role", "EMPLOYEE"),
            ("permissions", []),
            ("merchant_id", str(uuid4())),
            ("branch_id", str(uuid4())),
            ("is_active", False),
            ("password_hash", "invalid"),
        ):
            assert (
                await client.patch(ME, json=replacement(**{key: value}))
            ).status_code == 422
        wrong = await client.patch(ME, json=replacement(current_password="wrong"))
        assert (
            wrong.status_code == 403
            and wrong.json()["code"] == "INCORRECT_CURRENT_PASSWORD"
        )
        assert (
            await client.patch(ME, json=replacement(email="invalid"))
        ).status_code == 422
        verified = await proof(client, mail, other.email)
        for payload, code in (
            (replacement(other.username, email=user.email), "USERNAME_IN_USE"),
            (
                replacement(email=other.email, email_verification_id=verified),
                "EMAIL_IN_USE",
            ),
        ):
            conflict = await client.patch(ME, json=payload)
            assert conflict.status_code == 409 and conflict.json()["code"] == code
        assert (await client.get(ME)).json() == original
        assert (
            await client.patch(
                ME, json=replacement(), headers={"Origin": "http://invalid.example"}
            )
        ).status_code == 403
        cookie = client.cookies.get("access_token")
        assert (await client.post("/api/v1/auth/logout-all")).status_code == 204
        assert (
            await client.patch(ME, json=replacement(), cookies={"access_token": cookie})
        ).status_code == 401


async def test_profile_conflicting_concurrent_requests_are_atomic(
    browser, make_user, login, mail
):
    first = await make_user("first-admin", role=RoleName.SUPER_ADMIN)
    second = await make_user("second-admin", role=RoleName.SUPER_ADMIN)
    async with browser() as left, browser() as right:
        originals = [
            (await login(left, first.username)).json(),
            (await login(right, second.username)).json(),
        ]
        first_id = await proof(left, mail, "first@example.com")
        second_id = await proof(right, mail, "first@example.com")
        results = await asyncio.gather(
            left.patch(
                ME,
                json=replacement(
                    email="first@example.com", email_verification_id=first_id
                ),
            ),
            right.patch(
                ME,
                json=replacement(
                    email="first@example.com", email_verification_id=second_id
                ),
            ),
        )
        assert sorted(result.status_code for result in results) == [200, 409]
        for client, previous, response in zip(
            (left, right), originals, results, strict=True
        ):
            expected = previous if response.status_code == 409 else response.json()
            assert (await client.get(ME)).json() == expected


async def test_proof_is_session_bound_and_wrong_password_does_not_consume_it(
    browser, make_user, login, factory, mail
):
    user = await make_user("session-bound", role=RoleName.SUPER_ADMIN)
    email = "next@example.com"
    async with browser() as first, browser() as other:
        original = (await login(first, user.username)).json()
        await login(other, user.username)
        reference = await start(first, email)
        assert mail[email] == "000042"
        async with factory() as db:
            row = await db.get(EmailChangeChallenge, user.id)
            assert len(row.code_hash) == 64 and row.code_hash != mail[email]
        assert (
            await check_code(other, email, reference, mail[email])
        ).status_code == 422
        assert (
            await check_code(first, "elsewhere@example.com", reference, mail[email])
        ).status_code == 422
        results = await asyncio.gather(
            *(check_code(first, email, reference, mail[email]) for _ in range(2))
        )
        assert sorted(result.status_code for result in results) == [200, 422]
        data = replacement(email=email, email_verification_id=reference)
        assert (await other.patch(ME, json=data)).status_code == 422
        assert (
            await first.patch(ME, json={**data, "current_password": "wrong"})
        ).status_code == 403
        assert (await first.get(ME)).json() == original
        assert (await first.patch(ME, json=data)).status_code == 200
        assert (
            await first.patch(ME, json={**data, "full_name": "Replayed update"})
        ).status_code == 422
        assert (
            await check_code(first, email, reference, mail[email])
        ).status_code == 422


async def test_code_attempts_cooldown_resend_expiration_and_cancellation(
    browser, make_user, login, factory, mail
):
    user = await make_user("email-lifecycle", role=RoleName.SUPER_ADMIN)
    email = "lifecycle@example.com"
    async with browser() as client:
        await login(client, user.username)
        reference = await start(client, email)
        retry = await client.post(VERIFY, json={"email": email, "language": "ar"})
        assert retry.status_code == 429 and int(retry.headers["retry-after"]) in range(
            1, 61
        )
        for _ in range(5):
            assert (
                await check_code(client, email, reference, "999999")
            ).status_code == 422
        assert (await check_code(client, email, reference, mail[email])).json()[
            "code"
        ] == "EMAIL_VERIFICATION_REQUIRED"
        async with factory.begin() as db:
            row = await db.get(EmailChangeChallenge, user.id)
            row.created_at = datetime.now(UTC) - timedelta(minutes=12)
            row.expires_at = datetime.now(UTC) - timedelta(minutes=2)
        assert (
            await check_code(client, email, reference, mail[email])
        ).status_code == 422
        new = await proof(client, mail, email)
        assert new != reference
        assert (
            await client.request("DELETE", VERIFY, json={"challenge_id": new})
        ).status_code == 204
        assert (
            await client.patch(
                ME, json=replacement(email=email, email_verification_id=new)
            )
        ).status_code == 422


async def test_profile_respects_shared_verification_budget_and_read_only_owner(
    browser, make_user, make_tenant, login, monkeypatch
):
    from app.core.config import settings

    owner = await make_user(
        "read-only-owner",
        role=RoleName.MERCHANT_OWNER,
        tenant=await make_tenant(subscribed=False),
    )
    admin = await make_user("verification-limit", role=RoleName.SUPER_ADMIN)
    async with browser() as client, browser() as restricted:
        assert (await login(client, admin.username)).status_code == 200
        assert (await login(restricted, owner.username)).status_code == 200
        assert (await restricted.patch(ME, json=replacement())).json()[
            "code"
        ] == "SUBSCRIPTION_REQUIRED"
        monkeypatch.setattr(settings, "LOGIN_ACCOUNT_MAX_ATTEMPTS", 2)
        assert (
            await client.patch(ME, json=replacement(current_password="wrong"))
        ).status_code == 403
        assert (
            await client.patch(ME, json=replacement(current_password="wrong"))
        ).status_code == 429
        throttled = await client.patch(ME, json=replacement())
        assert (
            throttled.status_code == 429 and int(throttled.headers["retry-after"]) > 0
        )


async def test_employee_username_is_read_only_and_profile_write_remains_atomic(
    browser,
    make_tenant,
    make_user,
    login,
):
    tenant = await make_tenant("Profile branch")
    employee = await make_user("profile-clerk", tenant=tenant)
    async with browser() as client:
        assert (await login(client, employee.username)).status_code == 200
        identity = (await client.get(ME)).json()
        profile = dict(
            full_name="Updated Clerk",
            username="renamed-clerk",
            email=employee.email,
            current_password=PASSWORD,
        )
        rejected = await client.patch(ME, json=profile)
        assert rejected.status_code == 403
        assert rejected.json()["code"] == "EMPLOYEE_USERNAME_READ_ONLY"
        assert (await client.get(ME)).json() == identity
        updated = await client.patch(
            ME, json={**profile, "username": employee.username}
        )
        assert updated.status_code == 200
        assert updated.json()["full_name"] == profile["full_name"]
        assert updated.json()["branch_id"] == identity["branch_id"]

import re
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.db.database import runtime_role_is_restricted
from app.features.authorization.registry import RoleName
from app.main import app

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


def cookie_protected_operations():
    for path, item in app.openapi()["paths"].items():
        for method, operation in item.items():
            security = operation.get("security", [])
            if security and all(security):
                yield method.upper(), path


def fixture_path(path):
    return re.sub(r"\{[^}]+}", str(uuid4()), path)


async def oracle(client, method, path, expected):
    kwargs = {"json": {}} if method in {"POST", "PUT", "PATCH"} else {}
    response = await client.request(method, fixture_path(path), **kwargs)
    assert response.status_code == expected, (
        method,
        path,
        response.status_code,
        response.text,
    )
    error = response.json()
    assert error["request_id"] == response.headers["x-request-id"]
    assert "items" not in error and "total" not in error
    assert error["code"] == (
        "AUTHENTICATION_REQUIRED" if expected == 401 else "INSUFFICIENT_PERMISSIONS"
    )


async def test_every_session_operation_requires_a_valid_cookie(browser):
    operations = list(cookie_protected_operations())
    assert len(operations) == 186
    async with browser() as anonymous:
        for method, path in operations:
            await oracle(anonymous, method, path, 401)


async def test_platform_and_employee_route_families_deny_wrong_roles(
    browser, make_tenant, make_user, login
):
    tenant = await make_tenant("Checkpoint primary")
    await make_tenant("Checkpoint separate tenant")
    owner = await make_user(
        "checkpoint-owner", tenant=tenant, role=RoleName.MERCHANT_OWNER
    )
    employee = await make_user("checkpoint-employee", tenant=tenant)
    admin = await make_user("checkpoint-admin", role=RoleName.SUPER_ADMIN)
    async with (
        browser() as owner_client,
        browser() as worker_client,
        browser() as platform_client,
    ):
        for client, user in (
            (owner_client, owner),
            (worker_client, employee),
            (platform_client, admin),
        ):
            assert (await login(client, user.username)).status_code == 200
        denied = 0
        for method, path in cookie_protected_operations():
            if path.startswith(
                (
                    "/api/v1/merchants",
                    "/api/v1/merchant-owners",
                    "/api/v1/subscriptions",
                    "/api/v1/analytics/admin",
                    "/api/v1/admin/",
                )
            ):
                await oracle(owner_client, method, path, 403)
                await oracle(worker_client, method, path, 403)
                denied += 2
            elif path.startswith(
                (
                    "/api/v1/my/",
                    "/api/v1/analytics/merchant/",
                    "/api/v1/analytics/employee/",
                )
            ):
                await oracle(platform_client, method, path, 403)
                denied += 1
        assert denied >= 170


async def test_openapi_error_contract_and_failure_diagnostics(browser):
    schema = app.openapi()
    paths = schema["paths"]
    assert paths["/api/v1/auth/me"]["get"]["responses"]["401"]["content"][
        "application/json"
    ]["schema"] == {
        "$ref": "#/components/schemas/ErrorBody",
    }
    assert "request_id" in schema["components"]["schemas"]["ErrorBody"]["required"]
    assert "204" in paths["/api/v1/auth/logout"]["post"]["responses"]
    async with browser() as client:
        denied = await client.get("/api/v1/auth/me")
        assert denied.headers["www-authenticate"] == "APIKey"
        assert denied.headers["cache-control"] == "no-store"
        invalid = await client.post(
            "/api/v1/auth/login", json={"unexpected_secret_field": "diagnostic-marker"}
        )
        assert invalid.status_code == 422
        assert (
            invalid.json()["code"] == "VALIDATION_ERROR"
            and invalid.json()["field_errors"]
        )
        assert (
            "diagnostic-marker" not in invalid.text
            and "unexpected_secret_field" not in invalid.text
        )
        wrong_method = await client.delete("/api/v1/auth/me")
        assert (
            wrong_method.status_code == 405 and "GET" in wrong_method.headers["allow"]
        )
        oversized = await client.post("/api/v1/auth/login", content=b" " * 65537)
        assert (
            oversized.status_code == 413
            and oversized.json()["code"] == "CONTENT_TOO_LARGE"
        )
        assert oversized.json()["request_id"] == oversized.headers["x-request-id"]
        apple = await client.post("/apple-wallet/v1/log", json={"logs": "bad"})
        assert apple.status_code in {400, 404} and apple.content == b""


async def test_valid_public_wallet_proof_cannot_access_platform_operations(
    browser, make_tenant
):
    merchant, branches = await make_tenant("Proof isolation")
    async with browser() as client:
        response = await client.post(
            f"/api/v1/public/customers/enroll/{branches[0].registration_code}",
            json={
                "full_name": "Fixture member",
                "phone": "+12025550178",
                "date_of_birth": "2000-02-29",
            },
        )
        assert response.status_code == 202
        assert (await client.get("/api/v1/public/customers/wallet-session")).json()[
            "merchant_slug"
        ] == merchant.slug
        for path in (
            "/api/v1/analytics/admin/dashboard/finance",
            "/api/v1/admin/wallet/summary",
            "/api/v1/admin/marketing/summary",
            f"/api/v1/merchants/{merchant.id}/customers",
            "/api/v1/analytics/merchant/dashboard",
            "/api/v1/my/subscription/branches",
        ):
            await oracle(client, "GET", path, 401)


async def test_schema_owner_and_unnecessary_database_privileges_are_rejected(factory):
    engine = factory.kw["bind"]
    role = f"checkpoint_test_{uuid4().hex}"
    async with engine.connect() as connection:
        async with connection.begin() as transaction:
            assert not await runtime_role_is_restricted(connection)
            await connection.execute(text(f'CREATE ROLE "{role}" NOLOGIN'))
            await connection.execute(text(f'SET LOCAL ROLE "{role}"'))
            assert await runtime_role_is_restricted(connection)
            await connection.execute(text("RESET ROLE"))
            await connection.execute(text(f'GRANT pg_write_all_data TO "{role}"'))
            await connection.execute(text(f'SET LOCAL ROLE "{role}"'))
            assert not await runtime_role_is_restricted(connection)
            await connection.execute(text("RESET ROLE"))
            await connection.execute(text(f'REVOKE pg_write_all_data FROM "{role}"'))
            await connection.execute(text(f'GRANT TRUNCATE ON customers TO "{role}"'))
            await connection.execute(text(f'SET LOCAL ROLE "{role}"'))
            assert not await runtime_role_is_restricted(connection)
            await transaction.rollback()

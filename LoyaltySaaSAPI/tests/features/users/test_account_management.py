import pytest

from app.features.authorization.registry import RoleName

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
OWNERS = "/api/v1/merchant-owners"
OWNER = {
    "username": "Élodie",
    "full_name": "Élodie Example",
    "email": "OWNER@example.com",
    "password": "initial test password",
}


async def test_super_admin_create_search_filter_update_and_no_deletion(
    browser, make_user, login
):
    await make_user("platform", role=RoleName.SUPER_ADMIN)
    await make_user("other_role")
    merchant = {
        "name_ar": "اسم تجريبي",
        "name_en": "Example Merchant",
        "slug": "example-merchant",
        "business_type_ar": "تجارة التجزئة",
        "business_type_en": "Retail",
        "owner": OWNER,
        "first_branch": {
            "name_ar": "اسم تجريبي",
            "name_en": "Main",
            "address_ar": "شارع الاختبار",
            "address_en": "1 Test Street",
        },
    }
    async with browser() as client:
        assert (await client.get(OWNERS)).status_code == 401
        assert (await login(client, "platform")).status_code == 200
        assert (await client.post(OWNERS, json=OWNER)).status_code == 405
        assert (
            await client.post(
                "/api/v1/merchants",
                json={
                    **merchant,
                    "owner": {**OWNER, "role": "SUPER_ADMIN"},
                },
            )
        ).status_code == 422
        assert (
            await client.post(
                "/api/v1/merchants",
                json=merchant,
                headers={
                    "Origin": "https://untrusted.example",
                },
            )
        ).status_code == 403
        created = await client.post("/api/v1/merchants", json=merchant)
        assert created.status_code == 201, created.text
        owner = created.json()["owner"]
        assert owner["role"] == "MERCHANT_OWNER"
        assert owner["username"] == "élodie" and owner["email"] == "owner@example.com"
        assert "password" not in created.text
        assert (
            await client.post(
                "/api/v1/merchants",
                json={
                    **merchant,
                    "slug": "duplicate-username",
                    "owner": {**OWNER, "email": "other@example.com"},
                },
            )
        ).status_code == 409
        assert (
            await client.post(
                "/api/v1/merchants",
                json={
                    **merchant,
                    "slug": "duplicate-email",
                    "owner": {**OWNER, "username": "different"},
                },
            )
        ).status_code == 409
        item = f"{OWNERS}/{owner['id']}"
        assert (await client.get(item)).json() == owner
        assert (await client.patch(item, json={"is_active": False})).status_code == 422
        updated = await client.patch(item, json={"full_name": "Élodie Updated"})
        assert (
            updated.status_code == 200
            and updated.json()["full_name"] == "Élodie Updated"
        )
        results = await client.get(
            f"{OWNERS}?search=éLO&sort_by=username&is_active=true&page_size=1"
        )
        assert results.status_code == 200 and results.json()["total"] == 1
        assert results.json()["items"][0]["id"] == owner["id"]
        assert (await client.get(f"{OWNERS}?is_active=false")).json()["items"] == []
        assert (await client.delete(item)).status_code == 405


async def test_other_roles_and_unsupported_endpoints_are_denied(
    browser, make_user, login
):
    owner = await make_user("owner", role=RoleName.MERCHANT_OWNER)
    employee = await make_user("employee")
    admin = await make_user("platform", role=RoleName.SUPER_ADMIN)
    async with browser() as client:
        for account in (owner, employee):
            assert (await login(client, account.username)).status_code == 200
            assert (await client.get(OWNERS)).status_code == 403
            assert (
                await client.post("/api/v1/merchants", json=OWNER)
            ).status_code == 403
            assert (
                await client.patch(
                    f"{OWNERS}/{owner.id}", json={"full_name": "Attempt"}
                )
            ).status_code == 403
        assert (await login(client, "platform")).status_code == 200
        assert (await client.get(f"{OWNERS}/{admin.id}")).status_code == 404
        assert (await client.get(f"{OWNERS}/{employee.id}")).status_code == 404
        for path in ("employees", "roles", "permissions", "admins", "super-admins"):
            assert (await client.post(f"/api/v1/{path}", json=OWNER)).status_code == 404

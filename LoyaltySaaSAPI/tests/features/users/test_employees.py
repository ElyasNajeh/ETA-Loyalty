from uuid import uuid4

import pytest
from sqlalchemy import select

from app.features.authorization.model import UserPermission
from app.features.authorization.registry import PERMISSIONS, RoleName

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
URL = "/api/v1/my/employees"
AUTH = "/api/v1/auth"


async def test_employee_lifecycle_and_cross_merchant_guards(
    browser, factory, make_tenant, make_user, login
):
    one, other = await make_tenant("First"), await make_tenant("Second")
    merchant, branches = one
    _, foreign_branches = other
    owner_user = await make_user("owner", role=RoleName.MERCHANT_OWNER, tenant=one)
    await make_user("other", role=RoleName.MERCHANT_OWNER, tenant=other)
    await make_user("platform", role=RoleName.SUPER_ADMIN)
    foreign_employee = await make_user("foreign-employee", tenant=other)
    original = {
        "username": "cashier",
        "full_name": "Cashier Person",
        "email": "cashier@example.com",
        "password": "initial test password",
        "branch_id": str(branches[0].id),
    }
    foreign_branch = {"branch_id": str(foreign_branches[0].id)}
    async with (
        browser() as owner,
        browser() as outsider,
        browser() as platform,
        browser() as employee,
    ):
        for browser_client, name in (
            (owner, "owner"),
            (outsider, "other"),
            (platform, "platform"),
        ):
            assert (await login(browser_client, name)).status_code == 200
        assert (await platform.get(URL)).status_code == 403
        assert (
            await owner.post(URL, json={**original, **foreign_branch})
        ).status_code == 404
        assert (
            await owner.post(URL, json={**original, "role": "SUPER_ADMIN"})
        ).status_code == 422
        assert (
            await owner.post(URL, json={**original, "merchant_id": str(merchant.id)})
        ).status_code == 422
        created = await owner.post(URL, json=original)
        assert created.status_code == 201, created.text
        user = created.json()
        assert user["merchant_id"] == str(merchant.id) and user["branch_id"] == str(
            branches[0].id
        )
        item, foreign_item = f"{URL}/{user['id']}", f"{URL}/{foreign_employee.id}"
        assert (await owner.get(item)).json()["permissions"] == []
        assert (await owner.get(f"{URL}?branch_id={foreign_branches[0].id}")).json()[
            "total"
        ] == 0
        assert (await owner.get(f"{URL}?search=foreign&is_active=true")).json()[
            "total"
        ] == 0
        assert (
            await owner.get(f"{URL}?search=cash&branch_id={branches[0].id}&page_size=1")
        ).json()["total"] == 1
        assert (await outsider.get(f"{URL}?search=cash")).json()["total"] == 0
        assert (await owner.get(foreign_item)).status_code == 404
        assert (await outsider.get(item)).status_code == 404
        assert (
            await owner.patch(foreign_item, json={"full_name": "Outside"})
        ).status_code == 404
        assert (
            await owner.put(
                f"{foreign_item}/branch", json={"branch_id": str(branches[0].id)}
            )
        ).status_code == 404
        assert (
            await owner.put(
                f"{foreign_item}/permissions", json={"permissions": ["branch.read"]}
            )
        ).status_code == 404
        replacement = {
            "new_password": "changed test password",
            "password_confirmation": "changed test password",
        }
        assert (
            await owner.put(f"{foreign_item}/password", json=replacement)
        ).status_code == 404

        assert (await login(employee, "cashier")).status_code == 200
        own_branch = f"/api/v1/my/branches/{branches[0].id}"
        assert (await employee.get(own_branch)).status_code == 403
        permission_catalog = (await owner.get(f"{URL}/assignable-permissions")).json()
        assert [permission["code"] for permission in permission_catalog] == sorted(
            PERMISSIONS
        )
        assert (
            await owner.put(
                f"{item}/permissions", json={"permissions": ["users.manage"]}
            )
        ).status_code == 422
        grant = await owner.put(
            f"{item}/permissions", json={"permissions": ["branch.read"]}
        )
        assert grant.status_code == 200 and grant.json()["permissions"] == [
            "branch.read"
        ]
        listing = (
            await owner.get(
                URL, params={"branch_id": str(branches[0].id), "page_size": 1}
            )
        ).json()["items"]
        assert [row["id"] for row in listing] == [user["id"]]
        assert listing[0]["branch_name"] == branches[0].name and listing[0][
            "permissions"
        ] == ["branch.read"]
        assert (await employee.get(own_branch)).status_code == 200
        assert (
            await employee.get(f"/api/v1/my/branches/{branches[1].id}")
        ).status_code == 404
        assert (
            await employee.get(f"/api/v1/my/branches/{foreign_branches[0].id}")
        ).status_code == 404
        assert (await employee.get("/api/v1/my/branches")).status_code == 403
        assert (
            await employee.patch(
                own_branch, json={"name_ar": "اسم تجريبي", "name_en": "Escalation"}
            )
        ).status_code == 403
        assert (
            await employee.put(
                f"{item}/permissions", json={"permissions": ["branch.read"]}
            )
        ).status_code == 403
        async with factory() as db:
            grantor = await db.scalar(select(UserPermission.granted_by))
            assert grantor == owner_user.id
        assert (
            await owner.put(
                f"{item}/permissions",
                json={"permissions": ["branch.read", "loyalty.earn"]},
            )
        ).status_code == 200
        customer = await owner.post(
            "/api/v1/my/customers",
            json={
                "full_name": "Branch transfer member",
                "phone": "+12025550135",
                "date_of_birth": "2000-02-29",
                "registration_branch_id": str(branches[0].id),
            },
        )
        assert customer.status_code == 201
        earn = {"customer_id": customer.json()["id"], "purchase_amount": "100"}
        quote = await employee.post("/api/v1/my/loyalty/earn/preview", json=earn)
        assert quote.status_code == 200
        transaction = await employee.post(
            "/api/v1/my/loyalty/transactions",
            json={
                **earn,
                "settings_version": quote.json()["settings_version"],
                "expected_balance_before": quote.json()["balance_before"],
                "idempotency_key": str(uuid4()),
            },
        )
        assert transaction.status_code == 201
        assert (
            await owner.put(f"{item}/permissions", json={"permissions": []})
        ).status_code == 200
        assert (await employee.get(own_branch)).status_code == 403

        assert (
            await owner.put(f"{item}/branch", json=foreign_branch)
        ).status_code == 404
        await platform.put(
            f"/api/v1/merchants/{merchant.id}/branches/{branches[1].id}/status",
            json={"is_active": False},
        )
        assert (
            await owner.put(f"{item}/branch", json={"branch_id": str(branches[1].id)})
        ).status_code == 404
        await platform.put(
            f"/api/v1/merchants/{merchant.id}/branches/{branches[1].id}/status",
            json={"is_active": True},
        )
        assert (
            await owner.put(f"{item}/branch", json={"branch_id": str(branches[1].id)})
        ).status_code == 200
        assert (await employee.get(f"{AUTH}/me")).status_code == 401
        assert (await employee.post(f"{AUTH}/refresh")).status_code == 401
        assert (await login(employee, "cashier")).json()["branch_id"] == str(
            branches[1].id
        )
        history = (
            await owner.get(
                f"/api/v1/my/loyalty/transactions/{transaction.json()['id']}"
            )
        ).json()
        assert (
            history["branch_id"] == str(branches[0].id)
            and history["actor_user_id"] == user["id"]
        )
        assert (await owner.patch(item, json={"full_name": "Updated"})).json()[
            "full_name"
        ] == "Updated"
        assert (
            await owner.put(f"{item}/password", json=replacement)
        ).status_code == 204
        assert (await employee.get(f"{AUTH}/me")).status_code == 401
        assert (
            await login(employee, "cashier", replacement["new_password"])
        ).status_code == 200
        assert (await owner.put(f"{item}/status", json={"is_active": False})).json()[
            "is_active"
        ] is False
        assert (await employee.post(f"{AUTH}/refresh")).status_code == 401
        assert (
            await login(employee, "cashier", replacement["new_password"])
        ).status_code == 401
        assert (await owner.put(f"{item}/status", json={"is_active": True})).json()[
            "is_active"
        ] is True
        assert (await employee.get(f"{AUTH}/me")).status_code == 401
        assert (
            await login(employee, "cashier", replacement["new_password"])
        ).status_code == 200

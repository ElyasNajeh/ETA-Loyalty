from uuid import UUID

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.features.audit.model import AuditLog
from app.features.authorization.registry import RoleName
from app.features.customers.model import Customer

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
STAFF = "/api/v1/my/customers"
EMPLOYEES = "/api/v1/my/employees"


async def test_cross_branch_access_permissions_and_cross_merchant_guards(
    browser, factory, make_tenant, make_user, login
):
    one, two = await make_tenant("First"), await make_tenant("Second")
    merchant, branches = one
    foreign, foreign_branches = two
    staff_user = await make_user("employee", tenant=one)
    await make_user("owner", role=RoleName.MERCHANT_OWNER, tenant=one)
    await make_user("other", role=RoleName.MERCHANT_OWNER, tenant=two)
    await make_user("platform", role=RoleName.SUPER_ADMIN)
    async with (
        browser() as owner,
        browser() as employee,
        browser() as outsider,
        browser() as admin,
    ):
        for client, username in (
            (owner, "owner"),
            (employee, "employee"),
            (outsider, "other"),
            (admin, "platform"),
        ):
            assert (await login(client, username)).status_code == 200
        assert (
            await owner.post(
                STAFF,
                json={
                    "full_name": "Missing Branch",
                    "date_of_birth": "1990-02-28",
                    "phone": "0599123456",
                },
            )
        ).status_code == 422
        payload = {
            "full_name": "First Merchant Customer",
            "date_of_birth": "1990-02-28",
            "phone": "0599123456",
            "registration_branch_id": str(branches[1].id),
        }
        assert (
            await owner.post(
                STAFF,
                json={**payload, "registration_branch_id": str(foreign_branches[0].id)},
            )
        ).status_code == 404
        result = await owner.post(STAFF, json=payload)
        assert result.status_code == 201, result.text
        customer = result.json()
        assert customer["phone"] == "+970599123456" and customer[
            "registration_branch_id"
        ] == str(branches[1].id)
        assert customer["merchant_id"] == str(merchant.id)
        assert "date_of_birth" not in customer
        assert (
            await owner.post(STAFF, json={**payload, "phone": "00970599123456"})
        ).status_code == 409
        foreign_customer = await outsider.post(
            STAFF,
            json={
                **payload,
                "full_name": "Foreign Customer",
                "date_of_birth": "1990-02-28",
                "registration_branch_id": str(foreign_branches[0].id),
            },
        )
        assert foreign_customer.status_code == 201 and foreign_customer.json()[
            "merchant_id"
        ] == str(foreign.id)
        prefix, foreign_id = f"{STAFF}/{customer['id']}", foreign_customer.json()["id"]
        assert (
            await owner.patch(
                prefix, json={"registration_branch_id": str(branches[0].id)}
            )
        ).status_code == 422
        assert (
            await owner.patch(prefix, json={"merchant_id": str(foreign.id)})
        ).status_code == 422
        assert (await owner.delete(prefix)).status_code == 405
        assert (await outsider.get(prefix)).status_code == 404
        assert (await owner.get(f"{STAFF}/{foreign_id}")).status_code == 404
        assert (
            await outsider.patch(prefix, json={"full_name": "Attempt"})
        ).status_code == 404
        assert (
            await outsider.put(f"{prefix}/status", json={"is_active": False})
        ).status_code == 404
        assert (
            await outsider.post(
                f"{prefix}/recovery-links", json={"identity_verified": True}
            )
        ).status_code == 404
        assert (await outsider.get(f"{STAFF}?search=First%20Merchant")).json()[
            "total"
        ] == 0
        assert (
            await owner.get(f"{STAFF}?registration_branch_id={foreign_branches[0].id}")
        ).json()["total"] == 0

        permissions_url = f"/api/v1/my/employees/{staff_user.id}/permissions"
        assert (await employee.get(STAFF)).status_code == 403
        assert (await employee.post(STAFF, json=payload)).status_code == 403
        assert (
            await employee.patch(prefix, json={"full_name": "Denied"})
        ).status_code == 403
        assert (
            await employee.put(f"{prefix}/status", json={"is_active": False})
        ).status_code == 403
        assert (
            await employee.post(
                f"{prefix}/recovery-links", json={"identity_verified": True}
            )
        ).status_code == 403

        assert (
            await owner.put(permissions_url, json={"permissions": ["customers.view"]})
        ).status_code == 200
        result = await employee.get(
            f"{STAFF}?search=0599123456&is_active=true&sort_by=phone&sort_direction=desc&page_size=1"
        )
        assert (
            result.json()["total"] == 1
            and result.json()["items"][0]["id"] == customer["id"]
        )
        assert "date_of_birth" not in result.json()["items"][0]
        for permitted in (employee, owner):
            detail = await permitted.get(prefix)
            assert detail.status_code == 200
            assert detail.json()["date_of_birth"] == "1990-02-28"
        assert (await employee.get(f"{STAFF}?search=Foreign")).json()["total"] == 0
        assert (
            await employee.patch(prefix, json={"full_name": "Denied"})
        ).status_code == 403

        assert (
            await owner.put(permissions_url, json={"permissions": ["customers.create"]})
        ).status_code == 200
        assert (await employee.get(prefix)).status_code == 403
        assert (
            await employee.get(f"/api/v1/my/branches/{branches[0].id}/registration")
        ).status_code == 200
        assert (
            await employee.get(f"/api/v1/my/branches/{branches[1].id}/registration")
        ).status_code == 404
        new_customer = {
            "full_name": "Branch One",
            "date_of_birth": "1990-02-28",
            "phone": "+12025550143",
        }
        assert (
            await employee.post(
                STAFF,
                json={**new_customer, "registration_branch_id": str(branches[1].id)},
            )
        ).status_code == 403
        assert (await employee.post(STAFF, json=new_customer)).json()[
            "registration_branch_id"
        ] == str(branches[0].id)

        assert (
            await owner.put(permissions_url, json={"permissions": ["customers.update"]})
        ).status_code == 200
        assert (
            await employee.patch(
                prefix, json={"full_name": "Changed at another branch"}
            )
        ).status_code == 200
        assert (
            await employee.patch(f"{STAFF}/{foreign_id}", json={"full_name": "Denied"})
        ).status_code == 404

        assert (
            await owner.put(
                permissions_url, json={"permissions": ["customers.recover"]}
            )
        ).status_code == 200
        assert (
            await employee.post(
                f"{prefix}/recovery-links", json={"identity_verified": False}
            )
        ).status_code == 422
        assert (
            await employee.post(
                f"{prefix}/recovery-links", json={"identity_verified": True}
            )
        ).status_code == 201
        assert (
            await employee.post(
                f"{STAFF}/{foreign_id}/recovery-links", json={"identity_verified": True}
            )
        ).status_code == 404

        assert (
            await owner.put(
                permissions_url, json={"permissions": ["customers.change_status"]}
            )
        ).status_code == 200
        assert (
            await employee.put(f"{prefix}/status", json={"is_active": False})
        ).json()["is_active"] is False
        assert (
            await employee.post(
                f"{prefix}/recovery-links", json={"identity_verified": True}
            )
        ).status_code == 403
        assert (await owner.get(f"{STAFF}?is_active=false")).json()["total"] == 1
        assert (
            await employee.put(f"{prefix}/status", json={"is_active": True})
        ).json()["is_active"] is True

        admin_root = f"/api/v1/merchants/{merchant.id}/customers"
        assert (await admin.get(STAFF)).status_code == 403
        assert (await admin.post(STAFF, json=payload)).status_code == 403
        assert (await admin.get(f"{admin_root}?page_size=1")).json()["total"] == 2
        support_detail = await admin.get(f"{admin_root}/{customer['id']}")
        assert support_detail.status_code == 200
        assert "date_of_birth" not in support_detail.json()
        assert (await admin.get(f"{admin_root}/{foreign_id}")).status_code == 404
        assert (await admin.get(f"{admin_root}/count")).json()["total"] == 2
        assert (
            await admin.get(
                f"{admin_root}/count?registration_branch_id={branches[1].id}",
            )
        ).json()["total"] == 1
        assert (
            await admin.get(
                f"{admin_root}/count?registration_branch_id={foreign_branches[0].id}"
            )
        ).status_code == 404
        assert (
            await admin.patch(
                f"{admin_root}/{customer['id']}", json={"full_name": "Denied"}
            )
        ).status_code == 405
        assert (await admin.get("/api/v1/audit-logs")).status_code == 404
        assert (
            await owner.put(permissions_url, json={"permissions": ["customers.view"]})
        ).status_code == 200
        branch_status = (
            f"/api/v1/merchants/{merchant.id}/branches/{branches[0].id}/status"
        )
        assert (
            await admin.put(branch_status, json={"is_active": False})
        ).status_code == 200
        assert (await employee.get(prefix)).status_code == 401
        assert (await owner.get(prefix)).status_code == 200
        assert (
            await admin.put(branch_status, json={"is_active": True})
        ).status_code == 200
        assert (
            await owner.put(
                f"{EMPLOYEES}/{staff_user.id}/status", json={"is_active": False}
            )
        ).status_code == 200
        assert (await login(employee, "employee")).status_code == 401

    async with factory() as db:
        events = list(
            await db.scalars(
                select(AuditLog).where(AuditLog.merchant_id == merchant.id)
            )
        )
        support = [
            event for event in events if event.action.startswith("customer.support_")
        ]
        assert len(support) == 4 and all(
            event.actor_user_id is not None for event in support
        )
        assert all(
            "phone" not in event.details and "search" not in event.details
            for event in support
        )
        assert any(
            event.action == "customer.name_changed"
            and event.branch_id == branches[0].id
            for event in events
        )
        assert any(
            event.action == "customer.recovery_issued"
            and event.actor_user_id == staff_user.id
            for event in events
        )
        entity = await db.get(Customer, UUID(customer["id"]))
        assert str(entity.registration_branch_id) == customer["registration_branch_id"]

    with pytest.raises(IntegrityError, match="fk_customers_registration_branch"):
        async with factory.begin() as db:
            db.add(
                Customer(
                    merchant_id=merchant.id,
                    registration_branch_id=foreign_branches[0].id,
                    full_name="Synthetic",
                    phone="+12025550144",
                )
            )
    with pytest.raises(IntegrityError, match="registration scope is permanent"):
        async with factory.begin() as db:
            await db.execute(
                update(Customer)
                .where(Customer.id == UUID(customer["id"]))
                .values(
                    registration_branch_id=branches[0].id,
                )
            )

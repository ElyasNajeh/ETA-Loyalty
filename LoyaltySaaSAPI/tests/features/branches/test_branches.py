import pytest

from app.features.authorization.registry import BRANCH_READ, RoleName

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_branch_validation_and_scoped_listing(
    browser, make_tenant, make_user, login
):
    one, other = (
        await make_tenant("First Merchant"),
        await make_tenant("Second Merchant"),
    )
    merchant, branches = one
    foreign, foreign_branches = other
    await make_user("platform", role=RoleName.SUPER_ADMIN)
    await make_user("owner", role=RoleName.MERCHANT_OWNER, tenant=one)
    await make_user("other", role=RoleName.MERCHANT_OWNER, tenant=other)
    root = f"/api/v1/merchants/{merchant.id}/branches"
    async with browser() as platform, browser() as owner:
        assert (await login(platform, "platform")).status_code == 200
        assert (await login(owner, "owner")).status_code == 200
        data = {
            "name_ar": "اسم تجريبي",
            "name_en": "Extra",
            "address_ar": "شارع الاختبار",
            "address_en": "Extra Street",
        }
        for invalid in (
            {"proximity_enabled": True},
            {"latitude": 91},
            {"longitude": -181},
            {"latitude": 31.5},
            {"proximity_radius": 0},
            {"working_hours": {"made-up-day": []}},
            {"working_hours": {"mon": [{"opens": "27:00", "closes": "17:00"}]}},
            {"address_en": "bad\u0000address"},
            {"merchant_id": str(foreign.id)},
        ):
            assert (
                await platform.post(root, json={**data, **invalid})
            ).status_code == 422
        extra = await platform.post(
            root,
            json={
                **data,
                "proximity_enabled": True,
                "latitude": 0,
                "longitude": 0,
                "approach_locations": [{"latitude": 0.001, "longitude": 0}],
                "proximity_radius": 200,
                "proximity_message_ar": "بالقرب من متجرنا",
                "proximity_message_en": "Near our shop",
                "working_hours": {"mon": [{"opens": "18:00", "closes": "03:00"}]},
            },
        )
        assert extra.status_code == 201, extra.text
        item = extra.json()["id"]
        assert (
            await owner.patch(
                f"/api/v1/my/branches/{item}", json={"proximity_enabled": False}
            )
        ).status_code == 403
        trial = await platform.post(
            f"/api/v1/merchants/{merchant.id}/subscription/trial",
            json={"branch_ids": [item]},
        )
        assert trial.status_code == 201, trial.text
        response = await owner.patch(
            f"/api/v1/my/branches/{item}",
            json={"proximity_message_ar": None, "proximity_message_en": None},
        )
        assert response.status_code == 200
        assert (
            response.json()["proximity_enabled"]
            and response.json()["proximity_message"] is None
        )
        assert (
            await owner.patch(
                f"/api/v1/my/branches/{item}",
                json={
                    "proximity_enabled": False,
                    "proximity_message_ar": None,
                    "proximity_message_en": None,
                },
            )
        ).status_code == 200
        assert (
            await platform.patch(
                f"{root}/{item}", json={"proximity_radius": 250, "latitude": 31.5}
            )
        ).status_code == 403
        located = await platform.patch(
            f"{root}/{item}", json={"latitude": 31.5, "longitude": 35.1}
        )
        assert located.status_code == 200 and located.json()["latitude"] == 31.5
        assert (
            located.json()["proximity_radius"] == 200
            and not located.json()["proximity_enabled"]
        )
        assert (
            await platform.patch(f"{root}/{item}", json={"latitude": None})
        ).status_code == 422
        assert (
            await platform.patch(
                f"{root}/{item}", json={"latitude": None, "longitude": None}
            )
        ).status_code == 200
        assert (
            await owner.patch(f"/api/v1/my/branches/{item}", json={"is_active": False})
        ).status_code == 422
        assert (
            await owner.patch(
                f"/api/v1/my/branches/{item}", json={"merchant_id": str(foreign.id)}
            )
        ).status_code == 422
        assert (
            await owner.put(f"{root}/{item}/status", json={"is_active": False})
        ).status_code == 403
        assert (await owner.post("/api/v1/my/branches", json=data)).status_code == 405
        assert (await platform.delete(f"{root}/{item}")).status_code == 405
        assert (
            await platform.get(f"{root}/{foreign_branches[0].id}")
        ).status_code == 404
        assert (
            await platform.patch(
                f"{root}/{foreign_branches[0].id}",
                json={"latitude": 31, "longitude": 35},
            )
        ).status_code == 404
        assert (
            await owner.get(f"/api/v1/my/branches/{foreign_branches[0].id}")
        ).status_code == 404
        assert (
            await owner.patch(
                f"/api/v1/my/branches/{foreign_branches[0].id}",
                json={"name_ar": "اسم تجريبي", "name_en": "Other"},
            )
        ).status_code == 404
        result = await owner.get(
            "/api/v1/my/branches?search=Branch&page_size=1&is_active=true&sort_by=name"
        )
        assert result.status_code == 200
        assert result.json()["total"] == 2
        assert result.json()["items"][0]["id"] == str(branches[0].id)


async def test_branch_translation_filters_cannot_expand_scope(
    browser, make_tenant, make_user, login
):
    tenant, outside = await make_tenant(), await make_tenant()
    merchant, branches = tenant
    await make_user("branch-admin", role=RoleName.SUPER_ADMIN)
    await make_user("branch-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    employee = await make_user("branch-staff", role=RoleName.EMPLOYEE, tenant=tenant)
    root = "/api/v1/my/branches"
    payload = {
        "name_ar": "المركز",
        "name_en": "Centre",
        "address_ar": "شارع الورد",
        "address_en": "Rose Street",
    }
    async with browser() as admin, browser() as owner, browser() as staff:
        for client, username in ((admin, "branch-admin"), (owner, "branch-owner")):
            assert (await login(client, username)).status_code == 200
        assert (
            await owner.put(
                f"/api/v1/my/employees/{employee.id}/permissions",
                json={"permissions": [BRANCH_READ]},
            )
        ).status_code == 200
        assert (await login(staff, "branch-staff")).status_code == 200
        response = await admin.post(
            f"/api/v1/merchants/{merchant.id}/branches", json=payload
        )
        assert response.status_code == 201, response.text
        branch_id = response.json()["id"]
        assert (
            await admin.post(
                f"/api/v1/merchants/{outside[0].id}/branches", json=payload
            )
        ).status_code == 201
        for term in ("المركز", "الورد", "Centre", "Rose"):
            page = (
                await owner.get(
                    root,
                    params={
                        "search": term,
                        "page_size": 1,
                        "sort_by": "name",
                        "sort_language": "ar",
                    },
                )
            ).json()
            assert page["total"] == 1 and page["items"][0]["id"] == branch_id
        assert (await staff.get(f"{root}/{branch_id}")).status_code == 404
        assert (
            await staff.patch(f"{root}/{branches[0].id}", json={"name_ar": "فرع آخر"})
        ).status_code == 403
        proximity = {
            "proximity_message_ar": "أهلاً بك",
            "proximity_message_en": "Welcome",
        }
        assert (
            await admin.patch(
                f"/api/v1/merchants/{merchant.id}/branches/{branch_id}", json=proximity
            )
        ).status_code == 403
        trial = await admin.post(
            f"/api/v1/merchants/{merchant.id}/subscription/trial",
            json={"branch_ids": [branch_id]},
        )
        assert trial.status_code == 201, trial.text
        assert (
            await owner.patch(
                f"{root}/{branch_id}", json={"proximity_message_ar": "مرحباً"}
            )
        ).status_code == 422
        assert (
            await owner.patch(f"{root}/{branch_id}", json=proximity)
        ).status_code == 200


async def test_approach_locations_require_owner_scope_and_valid_distinct_pairs(
    browser,
    make_user,
    make_tenant,
    login,
):
    tenant = await make_tenant()
    merchant, branches = tenant
    _, outside = await make_tenant("Outside")
    await make_user("approaches", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    await make_user("approach-admin", role=RoleName.SUPER_ADMIN)
    await make_user("approach-employee", tenant=tenant)
    path = f"/api/v1/my/branches/{branches[0].id}"
    point = {"latitude": 31.0002, "longitude": 35, "label": "Entrance"}
    patch = {
        "latitude": 31,
        "longitude": 35,
        "apple_proximity_enabled": True,
        "proximity_radius": 1000,
    }
    async with browser() as owner, browser() as admin, browser() as employee:
        await login(owner, "approaches")
        await login(admin, "approach-admin")
        await login(employee, "approach-employee")
        data = {"approach_locations": [point]}
        assert (await employee.patch(path, json=data)).status_code == 403
        assert (
            await admin.patch(
                f"/api/v1/merchants/{merchant.id}/branches/{branches[0].id}", json=data
            )
        ).status_code == 403
        assert (
            await owner.patch(f"/api/v1/my/branches/{outside[0].id}", json=data)
        ).status_code == 404
        for invalid in [
            [],
            [point, point],
            [{"latitude": 31}],
            [dict(point, latitude=31.000001)],
            [dict(point, latitude=91)],
            [dict(point, longitude=-181)],
            [dict(point, latitude=True)],
            [dict(point, longitude="NaN")],
            [dict(point, latitude=31.00000001)],
            [dict(point, label="x" * 81)],
            [dict(point, label="a\x01b")],
            [dict(point, longitude=i) for i in range(10)],
        ]:
            response = await owner.patch(
                path, json={**patch, "approach_locations": invalid}
            )
            assert response.status_code == 422
        assert not (await owner.get(path)).json()["proximity_enabled"]
        valid = [dict(point, longitude=i) for i in range(9)]
        saved = await owner.patch(path, json={**patch, "approach_locations": valid})
        assert saved.status_code == 200 and saved.json()["approach_locations"] == valid
        assert (
            await owner.patch(path, json={"approach_locations": []})
        ).status_code == 422
        saved = await owner.patch(path, json=data)
        assert saved.json()["proximity_radius"] == 1000 and saved.json()[
            "approach_locations"
        ] == [point]
        disabled = await owner.patch(
            path, json={"proximity_enabled": False, "approach_locations": []}
        )
        assert disabled.status_code == 200 and not disabled.json()["proximity_enabled"]

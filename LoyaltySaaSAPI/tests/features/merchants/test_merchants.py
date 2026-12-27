import pytest
from sqlalchemy import func, select

from app.features.authorization.registry import RoleName
from app.features.branches.model import Branch
from app.features.merchants import service
from app.features.merchants.model import Merchant
from app.features.users.model import OWNER_ROLE, User

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
URL = "/api/v1/merchants"


def profile(number: int = 1) -> dict:
    return {
        "name_ar": "اسم تجريبي",
        "name_en": f"Example Shop {number}",
        "slug": f" Example-Shop-{number} ",
        "business_type_ar": "تجارة التجزئة",
        "business_type_en": "Retail",
        "phone": "+972 52 123 4567",
        "email": "hello@example.com",
        "owner": {
            "username": f"owner-{number}",
            "full_name": "Merchant Owner",
            "email": f"owner-{number}@example.com",
            "password": "initial test password",
        },
        "first_branch": {
            "name_ar": "اسم تجريبي",
            "name_en": "Main",
            "address_ar": "شارع الاختبار",
            "address_en": "123 Main Street",
        },
    }


async def test_create_list_and_update_platform_merchants(browser, make_user, login):
    await make_user("platform", role=RoleName.SUPER_ADMIN)
    async with browser() as platform, browser() as owner:
        assert (await login(platform, "platform")).status_code == 200
        for data in (
            {**profile(), "slug": "bad/slug"},
            {**profile(), "email": "invalid"},
            {**profile(), "phone": "calls"},
            {**profile(), "name_en": "   "},
            {key: value for key, value in profile().items() if key != "first_branch"},
        ):
            assert (await platform.post(URL, json=data)).status_code == 422
        created = await platform.post(
            URL, json={**profile(), "subscription": {"kind": "TRIAL"}}
        )
        assert created.status_code == 201, created.text
        merchant = created.json()
        assert merchant["slug"] == "example-shop-1"
        assert (
            merchant["id"]
            == merchant["owner"]["merchant_id"]
            == merchant["first_branch"]["merchant_id"]
        )
        assert merchant["owner"]["role"] == "MERCHANT_OWNER"
        assert "password" not in created.text
        assert (
            await platform.post(URL, json={**profile(2), "slug": "example-shop-1"})
        ).status_code == 409
        assert (await platform.post(URL, json=profile(2))).status_code == 201
        page = await platform.get(
            f"{URL}?search=Example&business_type=Retail&sort_by=name&page_size=1"
        )
        assert page.status_code == 200
        assert page.json()["total"] == 2 and len(page.json()["items"]) == 1
        assert (await platform.get(f"{URL}?page_size=101")).status_code == 422
        endpoint = f"{URL}/{merchant['id']}"
        result = await platform.patch(
            endpoint, json={"slug": " new-slug ", "email": None}
        )
        assert result.status_code == 200 and result.json()["slug"] == "new-slug"
        assert (await platform.delete(endpoint)).status_code == 405
        assert (await login(owner, "owner-1")).status_code == 200
        assert (await owner.get("/api/v1/my/merchant")).json()["id"] == merchant["id"]
        design = (await owner.get("/api/v1/my/merchant/card-design")).json()
        assert design["card_title_en"] == "Example Shop 1 Card"
        assert design["card_title_ar"] == f"بطاقة ولاء {merchant['name_ar']}"
        for blocked in (
            {"slug": "attempt"},
            {"is_active": False},
            {"merchant_id": merchant["id"]},
        ):
            assert (
                await owner.patch("/api/v1/my/merchant", json=blocked)
            ).status_code == 422
        assert (
            await owner.patch(
                "/api/v1/my/merchant",
                json={"description_ar": "وصف تجريبي", "description_en": "Updated"},
            )
        ).status_code == 200
        assert (await owner.get(endpoint)).status_code == 403


async def test_first_branch_failure_rolls_back_merchant_and_owner(
    browser, factory, make_user, login, monkeypatch
):
    await make_user("platform", role=RoleName.SUPER_ADMIN)
    real_insert = service.insert_branch

    async def fail_after_branch(*args, **kwargs):
        await real_insert(*args, **kwargs)
        raise RuntimeError("synthetic failure after all three inserts")

    monkeypatch.setattr(service, "insert_branch", fail_after_branch)
    async with browser() as client:
        assert (await login(client, "platform")).status_code == 200
        response = await client.post(URL, json=profile())
        assert response.status_code == 500
        assert "synthetic" not in response.text
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(Merchant)) == 0
        assert await db.scalar(select(func.count()).select_from(Branch)) == 0
        assert (
            await db.scalar(
                select(func.count()).select_from(User).where(User.role_id == OWNER_ROLE)
            )
            == 0
        )


async def test_bilingual_validation_search_and_sort(
    browser, factory, make_tenant, make_user, login
):
    legacy, _ = await make_tenant("Legacy % Shop")
    async with factory.begin() as db:
        merchant = await db.get(Merchant, legacy.id)
        merchant.description = "وصف قديم"
    await make_user("bilingual-platform", role=RoleName.SUPER_ADMIN)
    async with browser() as platform:
        assert (await login(platform, "bilingual-platform")).status_code == 200
        legacy_url = f"{URL}/{legacy.id}"
        original = (await platform.get(legacy_url)).json()
        assert (
            original["name"] == "Legacy % Shop"
            and original["name_ar"] is original["name_en"] is None
        )
        assert (
            original["description"] == "وصف قديم" and original["description_ar"] is None
        )
        response = await platform.patch(legacy_url, json={"name_ar": "متجر قديم"})
        assert response.status_code == 422
        assert response.headers["x-request-id"]
        assert any(
            error["loc"] == ["body", "name_en"]
            and error["type"] == "translation_required"
            for error in response.json()["detail"]
        )
        assert (
            await platform.patch(legacy_url, json={"phone": None})
        ).status_code == 200
        assert (
            await platform.patch(legacy_url, json={"description_ar": None})
        ).status_code == 422
        assert (
            await platform.patch(
                legacy_url, json={"description_ar": None, "description_en": None}
            )
        ).status_code == 200
        missing = profile()
        del missing["business_type_en"]
        for payload in (
            missing,
            {**profile(), "name_ar": " \u2003 "},
            {**profile(), "description_ar": "وصف"},
            {
                **profile(),
                "first_branch": {
                    "name_ar": "فرع",
                    "name_en": "Branch",
                    "address_en": "Street",
                },
            },
            {**profile(), "name_ar": "س" * 201},
            {**profile(), "name": "Former request field"},
        ):
            response = await platform.post(URL, json=payload)
            assert response.status_code == 422, response.text
        one = await platform.post(
            URL,
            json={
                **profile(),
                "name_ar": "بستان",
                "name_en": "A Café",
                "description_en": " \t ",
            },
        )
        two = await platform.post(
            URL,
            json={
                **profile(2),
                "name_ar": "أزهار",
                "name_en": "Z Market",
                "description_ar": "خصم ٥٠٪",
                "description_en": "Save 50% today",
            },
        )
        assert one.status_code == two.status_code == 201, (one.text, two.text)
        assert one.json()["description_en"] is None
        for search, merchant in (
            ("بستان", one),
            ("Café", one),
            ("٥٠٪", two),
            ("Save 50%", two),
        ):
            data = (
                await platform.get(
                    URL, params={"search": search, "business_type": "تجارة التجزئة"}
                )
            ).json()
            assert (
                data["total"] == 1 and data["items"][0]["id"] == merchant.json()["id"]
            )
        assert (await platform.get(URL, params={"search": "%"})).json()["total"] == 2
        for language, expected in (("ar", two), ("en", one)):
            data = (
                await platform.get(
                    URL,
                    params={
                        "sort_by": "name",
                        "sort_language": language,
                        "page_size": 1,
                    },
                )
            ).json()
            assert (
                data["total"] == 3 and data["items"][0]["id"] == expected.json()["id"]
            )
            last = (
                await platform.get(
                    URL,
                    params={
                        "sort_by": "name",
                        "sort_language": language,
                        "page_size": 1,
                        "page": 3,
                    },
                )
            ).json()
            assert last["items"][0]["id"] == str(legacy.id)
        assert (
            await platform.get(URL, params={"sort_by": "name", "sort_language": "fr"})
        ).status_code == 422
        endpoint = f"{URL}/{two.json()['id']}"
        changed = await platform.patch(
            endpoint, json={"name_ar": "متجر الأزهار", "description_ar": "خصم اليوم"}
        )
        assert changed.status_code == 200 and changed.json()["name"] == "Z Market"
        assert changed.json()["description_en"] == "Save 50% today"
        assert (
            await platform.patch(endpoint, json={"description_en": " "})
        ).status_code == 422
        cleared = await platform.patch(
            endpoint, json={"description_en": " ", "description_ar": None}
        )
        assert cleared.status_code == 200 and cleared.json()["description"] is None

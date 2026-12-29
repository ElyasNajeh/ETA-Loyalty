from io import BytesIO

import pytest
from PIL import Image, PngImagePlugin

from app.core.config import settings
from app.core.request_limits import MAX_IMAGE_BYTES
from app.features.authorization.registry import RoleName
from app.features.branches.model import Branch
from app.features.loyalty.model import LoyaltySettings, ProgramType
from app.features.merchants import logos
from app.features.merchants.model import Merchant
from app.shared.images import image_path

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
OWN_LOGO = "/api/v1/my/merchant/logo"
EMPLOYEE_LOGO = "/api/v1/my/merchant/branding/logo"
EMPLOYEE_NAMES = "/api/v1/my/merchant/branding"


def image_bytes(color, format="PNG"):
    output = BytesIO()
    Image.new("RGB", (24, 24), color).save(output, format=format)
    return output.getvalue()


async def test_employee_logo_uses_live_own_scope(
    browser, make_tenant, make_user, login, factory, monkeypatch, tmp_path
):
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    own = await make_tenant()
    other = await make_tenant("Other Merchant")
    async with factory.begin() as db:
        merchant = await db.get(Merchant, own[0].id)
        merchant.name_ar, merchant.name_en = "المتجر", "Test Merchant"
        branch = await db.get(Branch, own[1][0].id)
        branch.name_ar, branch.name_en = "الفرع", "Branch 1"
        loyalty = await db.get(LoyaltySettings, own[0].id)
        loyalty.program_type = ProgramType.STAMPS
    await make_user("branding-owner", role=RoleName.MERCHANT_OWNER, tenant=own)
    await make_user("branding-employee", tenant=own)
    await make_user("other-employee", tenant=other)
    async with (
        browser() as owner,
        browser() as employee,
        browser() as foreign,
        browser() as guest,
    ):
        assert (await guest.get(EMPLOYEE_LOGO)).status_code == 401
        assert (await guest.get(EMPLOYEE_NAMES)).status_code == 401
        assert (await login(owner, "branding-owner")).status_code == 200
        assert (await login(employee, "branding-employee")).status_code == 200
        assert (await login(foreign, "other-employee")).status_code == 200
        assert (await employee.get(EMPLOYEE_LOGO)).status_code == 404
        assert (
            await owner.put(
                OWN_LOGO, files={"file": ("fixture.png", image_bytes("green"))}
            )
        ).status_code == 200
        assert (await owner.get(EMPLOYEE_LOGO)).status_code == 403
        assert (await owner.get(EMPLOYEE_NAMES)).status_code == 403
        assert (
            await foreign.get(EMPLOYEE_NAMES, params={"merchant_id": str(own[0].id)})
        ).json()["merchant"] == {
            "name": "Other Merchant",
            "name_ar": None,
            "name_en": None,
        }
        names = await employee.get(
            EMPLOYEE_NAMES, params={"branch_id": str(own[1][1].id)}
        )
        assert names.status_code == 200
        assert "no-store" in names.headers["cache-control"]
        assert names.json() == {
            "program_type": "STAMPS",
            "merchant": {
                "name": "Test Merchant",
                "name_ar": "المتجر",
                "name_en": "Test Merchant",
            },
            "branch": {"name": "Branch 1", "name_ar": "الفرع", "name_en": "Branch 1"},
        }
        assert (
            await foreign.get(EMPLOYEE_LOGO, params={"merchant_id": str(own[0].id)})
        ).status_code == 404
        served = await employee.get(
            EMPLOYEE_LOGO, params={"merchant_id": str(other[0].id)}
        )
        assert served.status_code == 200
        assert served.headers["content-type"] == "image/png"
        assert "no-store" in served.headers["cache-control"]
        assert served.content == (await owner.get(OWN_LOGO)).content
        async with factory.begin() as db:
            branch = await db.get(Branch, own[1][0].id)
            branch.is_active = False
        assert (await employee.get(EMPLOYEE_LOGO)).status_code == 401
        assert (await employee.get(EMPLOYEE_NAMES)).status_code == 401


async def test_logo_rejects_unapproved_formats_and_strips_metadata(
    browser, make_tenant, make_user, login, monkeypatch, tmp_path
):
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    tenant = await make_tenant()
    owner = await make_user("image-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    async with browser() as client:
        assert (await login(client, owner.username)).status_code == 200
        gif = await client.put(
            OWN_LOGO,
            files={"file": ("logo.png", image_bytes("green", "GIF"), "image/png")},
        )
        assert gif.status_code == 422
        tiff = await client.put(
            OWN_LOGO,
            files={"file": ("logo.png", image_bytes("green", "TIFF"), "image/png")},
        )
        assert tiff.status_code == 422
        output = BytesIO()
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("Comment", "private metadata")
        Image.new("RGB", (24, 24), "green").save(output, format="PNG", pnginfo=metadata)
        saved = await client.put(
            OWN_LOGO, files={"file": ("logo.png", output.getvalue(), "image/png")}
        )
        assert saved.status_code == 200
        served = await client.get(OWN_LOGO)
        assert (
            served.status_code == 200 and served.headers["content-type"] == "image/png"
        )
        with Image.open(BytesIO(served.content)) as logo:
            assert logo.format == "PNG" and logo.size == (24, 24)
            assert "Comment" not in logo.info


async def test_logo_upload_replacement_and_cross_tenant_rejection(
    browser, make_tenant, make_user, login, monkeypatch, tmp_path
):
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    one, other = (
        await make_tenant("First Merchant"),
        await make_tenant("Other Merchant"),
    )
    merchant, _ = one
    foreign, _ = other
    await make_user("owner", role=RoleName.MERCHANT_OWNER, tenant=one)
    await make_user("other", role=RoleName.MERCHANT_OWNER, tenant=other)
    await make_user("employee", tenant=one)
    await make_user("platform", role=RoleName.SUPER_ADMIN)
    async with (
        browser() as owner,
        browser() as other_owner,
        browser() as platform,
        browser() as employee,
    ):
        for client, name in (
            (owner, "owner"),
            (other_owner, "other"),
            (platform, "platform"),
            (employee, "employee"),
        ):
            assert (await login(client, name)).status_code == 200
        assert (await owner.get(OWN_LOGO)).status_code == 404
        invalid = await owner.put(
            OWN_LOGO, files={"file": ("valid.png", b"not an image", "image/png")}
        )
        assert invalid.status_code == 422
        oversize = await owner.put(
            OWN_LOGO,
            files={"file": ("large.png", b"x" * (MAX_IMAGE_BYTES + 1), "image/png")},
        )
        assert oversize.status_code == 413
        first = await owner.put(
            OWN_LOGO,
            files={
                "file": ("../../unsafe.jpg", image_bytes("red", "JPEG"), "image/jpeg")
            },
        )
        assert first.status_code == 200, first.text
        reference = first.json()["logo"]
        path = image_path("merchant-logos", merchant.id, reference)
        assert path.is_file() and "unsafe" not in reference
        response = await platform.get(f"/api/v1/merchants/{merchant.id}/logo")
        assert (
            response.status_code == 200
            and response.headers["content-type"] == "image/png"
        )
        assert (await other_owner.get(OWN_LOGO)).status_code == 404
        for attacker in (other_owner, employee):
            assert (
                await attacker.put(
                    f"/api/v1/merchants/{merchant.id}/logo",
                    files={"file": ("test.png", image_bytes("blue"))},
                )
            ).status_code == 403
        assert (
            await owner.get(f"/api/v1/merchants/{foreign.id}/logo")
        ).status_code == 403
        assert (await employee.get(OWN_LOGO)).status_code == 403
        second = await owner.put(
            OWN_LOGO, files={"file": ("test.png", image_bytes("blue"))}
        )
        assert second.status_code == 200 and second.json()["logo"] != reference
        assert (
            not path.exists()
            and image_path(
                "merchant-logos", merchant.id, second.json()["logo"]
            ).is_file()
        )

        async def fail(*args, **kwargs):
            raise RuntimeError("synthetic storage database failure")

        monkeypatch.setattr(logos.crud, "update", fail)
        failed = await owner.put(
            OWN_LOGO, files={"file": ("test.png", image_bytes("green"))}
        )
        assert failed.status_code == 500
        assert set(path.parent.iterdir()) == {
            image_path("merchant-logos", merchant.id, second.json()["logo"])
        }
        assert (await owner.get(OWN_LOGO)).status_code == 200

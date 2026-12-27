import asyncio
import json
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import func, select

from app.core.config import settings
from app.features.audit.model import AuditLog
from app.features.authorization.registry import RoleName
from app.features.branches.model import Branch
from app.features.wallet import branch_design
from app.features.wallet.model import GoogleClass, JobStatus, WalletJob
from tests.features.wallet.test_google_wallet import (
    API,
    decode,
    enroll,
    issue_path,
    reviewed,
)
from tests.features.wallet.test_google_wallet import google_browser as google_browser
from tests.features.wallet.test_google_wallet import (
    google_configuration as google_configuration,
)
from tests.features.wallet.test_google_wallet import google_provider as google_provider

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
MANAGE = f"{API}/my/wallet"
PRIVATE = f"{API}/public/customers/wallet-session"


def image(kind: str) -> bytes:
    data = BytesIO()
    Image.new("RGB", (160, 100), "#142C44").save(data, format=kind)
    return data.getvalue()


async def test_customized_branch_google_review_preserves_existing_assignment(
    google_browser,
    google_provider,
    google_configuration,
    make_tenant,
    make_user,
    login,
):
    tenant = await make_tenant("Card Design Fixture")
    merchant, branches = tenant
    owner = await make_user(
        "card-design-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    outsider = await make_user("card-design-outsider", role=RoleName.MERCHANT_OWNER)
    edit = f"{API}/my/branches/{branches[0].id}/card-design"
    async with (
        google_browser() as old,
        google_browser() as new,
        google_browser() as second,
        google_browser() as staff,
        google_browser() as other,
    ):
        assert (await login(staff, owner.username)).is_success
        assert (await login(other, outsider.username)).is_success
        assert (await other.get(edit)).status_code == 404
        assert (await other.put(edit, data={"data": "{}"})).status_code == 404
        assert (await old.get(f"{PRIVATE}/design/logo")).status_code == 401
        initial = await staff.get(edit)
        assert initial.status_code == 200 and initial.json()["customized"] is False
        assert (await enroll(old, branches[0])).status_code == 202
        await reviewed(old, google_provider, merchant)
        old_id = decode(await old.post(issue_path(merchant)), google_configuration)
        default_id = google_provider.objects[old_id]["classId"]
        rejected = await staff.put(
            edit,
            data={"data": '{"background_color":"#112244"}'},
            files={"logo": ("fixture.tiff", image("TIFF"), "image/tiff")},
        )
        assert rejected.status_code in (415, 422), rejected.text
        assert (await staff.get(edit)).json()["customized"] is False
        saved = await staff.put(
            edit,
            data={
                "data": json.dumps(
                    {
                        "card_title_ar": "بطاقة الفرع",
                        "card_title_en": "Branch Card",
                        "background_color": "#344456",
                    }
                )
            },
            files={"logo": ("logo.png", image("PNG"), "image/png")},
        )
        assert saved.is_success and saved.json()["has_custom_logo"], saved.text
        branding = await old.get(PRIVATE)
        assert branding.json()["appearance"]["title"] == "Branch Card"
        logo = await old.get(f"{PRIVATE}/design/logo")
        assert logo.is_success and logo.headers["cache-control"] == "no-store"
        assert logo.content.startswith(b"\x89PNG")
        assert (await enroll(new, branches[0], "+12025550144")).status_code == 202
        pending = await new.post(issue_path(merchant))
        assert (
            pending.status_code == 409
            and pending.json()["detail"]["code"] == "GOOGLE_CLASS_REVIEW_REQUIRED"
        )
        (custom_id,) = set(google_provider.classes) - {default_id}
        custom = google_provider.classes[custom_id]
        assert custom["programName"] == "Branch Card"
        assert custom["hexBackgroundColor"] == "#344456"
        custom["reviewStatus"] = "APPROVED"
        new_id = decode(await new.post(issue_path(merchant)), google_configuration)
        assert google_provider.objects[new_id]["classId"] == custom_id
        assert (
            decode(await old.post(issue_path(merchant)), google_configuration) == old_id
        )
        assert google_provider.objects[old_id]["classId"] == default_id
        assert (await enroll(second, branches[1], "+12025550145")).status_code == 202
        second_id = decode(
            await second.post(issue_path(merchant)), google_configuration
        )
        assert google_provider.objects[second_id]["classId"] == default_id
        counts = await staff.get(
            f"{MANAGE}/summary",
            params={"provider": "GOOGLE", "branch_id": branches[0].id},
        )
        assert counts.is_success and counts.json()["google_save_links"] == 2, (
            counts.text
        )
        assert counts.json()["approved_classes"] == 1
        assert counts.json()["device_reports"] == 0
        records = await staff.get(
            f"{MANAGE}/records",
            params={"provider": "GOOGLE", "branch_id": branches[0].id, "page_size": 1},
        )
        assert (
            records.is_success
            and records.json()["total"] == 2
            and records.json()["total_pages"] == 2
        ), records.text
        assert records.json()["items"][0]["class_review"] == "APPROVED"
        assert "object_id" not in records.json()["items"][0]
        assert (
            await other.get(
                f"{MANAGE}/records",
                params={"provider": "GOOGLE", "branch_id": branches[0].id},
            )
        ).status_code == 404


async def test_owner_google_retry_requires_owned_covered_branch_and_serializes(
    google_browser,
    make_tenant,
    make_user,
    login,
    factory,
):
    tenant = await make_tenant()
    merchant, branches = tenant
    branch = branches[0].id
    owner = await make_user(
        "wallet-retry-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    employee = await make_user("wallet-retry-employee", tenant=tenant)
    outsider = await make_user("wallet-retry-outsider", role=RoleName.MERCHANT_OWNER)
    async with factory.begin() as db:
        uncovered = Branch(
            merchant_id=merchant.id, name="Uncovered", address="3 Fixture Street"
        )
        db.add(uncovered)
        await db.flush()
        ready = GoogleClass(
            merchant_id=merchant.id, branch_id=branch, class_id="12.class-" + "a" * 32
        )
        blocked = GoogleClass(
            merchant_id=merchant.id,
            branch_id=uncovered.id,
            class_id="12.class-" + "b" * 32,
        )
        terminal = GoogleClass(
            merchant_id=merchant.id,
            branch_id=branches[1].id,
            class_id="12.class-" + "c" * 32,
        )
        db.add_all([ready, blocked, terminal])
        await db.flush()
        failed = WalletJob(
            merchant_id=merchant.id,
            google_class_id=ready.id,
            status=JobStatus.FAILED,
            last_error="GOOGLE_RATE_LIMIT",
        )
        uncovered_job = WalletJob(
            merchant_id=merchant.id,
            google_class_id=blocked.id,
            status=JobStatus.FAILED,
            last_error="GOOGLE_RATE_LIMIT",
        )
        terminal_job = WalletJob(
            merchant_id=merchant.id,
            google_class_id=terminal.id,
            status=JobStatus.FAILED,
            last_error="Private provider data",
        )
        db.add_all([failed, uncovered_job, terminal_job])

    listing = f"{MANAGE}/google/jobs"
    async with (
        google_browser() as staff,
        google_browser() as worker,
        google_browser() as other,
    ):
        for client, account in ((staff, owner), (worker, employee), (other, outsider)):
            assert (await login(client, account.username)).is_success
        response = await staff.get(listing, params={"status": "FAILED"})
        assert response.is_success and response.json()["total"] == 3, response.text
        rows = {row["id"]: row for row in response.json()["items"]}
        assert rows[str(failed.id)]["can_retry"]
        assert (
            not rows[str(uncovered_job.id)]["can_retry"]
            and not rows[str(terminal_job.id)]["can_retry"]
        )
        assert (
            "Private provider data" not in response.text
            and "last_error" not in response.text
        )
        assert (await worker.get(listing)).status_code == 403
        endpoint = f"{listing}/{failed.id}/retry"
        assert (
            await worker.post(endpoint, params={"branch_id": branch})
        ).status_code == 403
        assert (
            await other.post(endpoint, params={"branch_id": branch})
        ).status_code == 404
        assert (
            await staff.post(endpoint, params={"branch_id": branches[1].id})
        ).status_code == 404
        assert (
            await staff.post(
                f"{listing}/{uncovered_job.id}/retry",
                params={"branch_id": uncovered.id},
            )
        ).status_code == 403
        assert (
            await staff.post(
                f"{listing}/{terminal_job.id}/retry",
                params={"branch_id": branches[1].id},
            )
        ).status_code == 409
        results = await asyncio.gather(
            *(staff.post(endpoint, params={"branch_id": branch}) for _ in range(2))
        )
        assert sorted(response.status_code for response in results) == [204, 409], [
            r.text for r in results
        ]
        after = await staff.get(
            listing, params={"branch_id": branch, "status": "FAILED"}
        )
        assert not after.json()["items"][0]["can_retry"]
    async with factory() as db:
        assert (
            await db.scalar(
                select(func.count()).where(WalletJob.google_class_id == ready.id)
            )
            == 2
        )
        audit = await db.scalar(
            select(AuditLog).where(AuditLog.action == "wallet.update_retry")
        )
        assert audit.actor_user_id == owner.id and audit.branch_id == branch


async def test_branch_image_reset_and_failed_save_keep_files_consistent(
    google_browser,
    make_tenant,
    make_user,
    login,
    monkeypatch,
):
    tenant = await make_tenant("Branch image rollback")
    _, branches = tenant
    owner = await make_user(
        "branch-file-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant
    )
    endpoint = f"{API}/my/branches/{branches[0].id}/card-design"
    files = {"logo": ("fixture.png", image("PNG"), "image/png")}
    async with google_browser() as staff:
        assert (await login(staff, owner.username)).is_success
        saved = await staff.put(endpoint, data={"data": "{}"}, files=files)
        assert saved.is_success and saved.json()["has_custom_logo"], saved.text
        original = list(Path(settings.UPLOAD_DIR).rglob("*.png"))
        assert len(original) == 1
        conflict = await staff.put(
            endpoint, data={"data": '{"remove_logo":true}'}, files=files
        )
        assert conflict.status_code == 422

        def audit_unavailable(*args, **kwargs):
            raise OSError("Synthetic audit failure")

        with monkeypatch.context() as failure:
            failure.setattr(branch_design, "record", audit_unavailable)
            response = await staff.put(
                endpoint, data={"data": '{"background_color":"#884422"}'}, files=files
            )
        assert response.status_code == 500
        assert "Synthetic audit failure" not in response.text
        assert list(Path(settings.UPLOAD_DIR).rglob("*.png")) == original
        assert (await staff.get(endpoint)).json()["background_color"] == saved.json()[
            "background_color"
        ]

        reset = await staff.put(endpoint, data={"data": '{"remove_logo":true}'})
        assert reset.is_success and not reset.json()["has_custom_logo"], reset.text
        assert list(Path(settings.UPLOAD_DIR).rglob("*.png")) == []
        assert (await staff.get(f"{endpoint}/images/logo")).status_code == 404

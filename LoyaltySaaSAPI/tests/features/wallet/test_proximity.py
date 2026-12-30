import asyncio
import json
from datetime import datetime, timedelta, timezone
from io import BytesIO
from uuid import UUID, uuid4
from zipfile import ZipFile

import pytest
from sqlalchemy import select

from app.features.authorization.registry import RoleName
from app.features.branches.model import Branch
from app.features.wallet.model import GoogleClass, WalletJob, WalletPass
from app.features.wallet.proximity import (
    BUSINESS_ZONE,
    google_locations,
    open_at,
    pass_locations,
)
from app.features.merchants.model import Merchant
from app.features.marketing.service import day_window

API = "/api/v1"


def test_weekly_hours_and_business_day_use_local_time_with_dst():
    hours = {"mon": [{"opens": "18:00", "closes": "03:00"}], "tue": [], "sun": []}
    times = [(21, 18, True), (22, 2, True), (22, 3, False), (22, 10, False)]
    for day, hour, expected in times:
        local = datetime(2026, 12, day, hour, tzinfo=BUSINESS_ZONE)
        assert open_at(hours, local.astimezone(timezone.utc)) is expected
    assert open_at(None, datetime.now(timezone.utc)) is None
    days = [datetime(2026, 10, day, 12, tzinfo=BUSINESS_ZONE) for day in range(20, 30)]
    fallback_day = next(
        instant
        for instant in days
        if day_window(instant)[1] - day_window(instant)[0] == timedelta(hours=25)
    )
    start, end = day_window(fallback_day)
    assert (
        start.astimezone(BUSINESS_ZONE).hour == end.astimezone(BUSINESS_ZONE).hour == 0
    )
    # Both occurrences of the repeated local hour have the same opening decision.
    fold_start = start + timedelta(hours=1, minutes=30)
    weekday = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")[fallback_day.weekday()]
    repeating = {weekday: [{"opens": "00:00", "closes": "03:00"}]}
    assert open_at(repeating, fold_start) and open_at(
        repeating, fold_start + timedelta(hours=1)
    )


def metadata(response):
    assert response.status_code == 200
    with ZipFile(BytesIO(response.content)) as archive:
        return json.loads(archive.read("pass.json"))


@pytest.mark.integration
@pytest.mark.asyncio
async def test_merchant_wide_location_cap_jobs_and_no_identity_change(
    wallet_signer,
    browser,
    factory,
    make_tenant,
    make_user,
    login,
    cover_trial_branches,
):
    tenant = await make_tenant("Walkable Coffee")
    merchant, existing = tenant
    other, _ = await make_tenant("Other")
    owner = await make_user("nearby-owner", role=RoleName.MERCHANT_OWNER, tenant=tenant)
    admin = await make_user("nearby-support", role=RoleName.SUPER_ADMIN)
    await make_user("nearby-employee", tenant=tenant)
    configured_ids = []
    configured_branches = []
    async with factory.begin() as db:
        for number in range(11):
            branch_id = uuid4()
            configured_ids.append(branch_id)
            configured_branches.append(
                Branch(
                    id=branch_id,
                    merchant_id=merchant.id,
                    name=f"Shop {number}",
                    address="Synthetic location",
                    latitude=31 + number / 20,
                    longitude=35,
                    proximity_enabled=True,
                    proximity_radius=150 - number * 3,
                    proximity_message="Shop zero" if number == 0 else None,
                    created_at=datetime(2026, 1, 1, tzinfo=timezone.utc)
                    + timedelta(minutes=number),
                )
            )
        db.add_all(configured_branches)
        outside = Branch(
            merchant_id=other.id,
            name="Outside",
            address="Foreign",
            latitude=44,
            longitude=45,
            proximity_enabled=True,
        )
        db.add(outside)
        await db.flush()
        await cover_trial_branches(db, merchant.id, configured_branches)
        await cover_trial_branches(db, other.id, [outside])
        db.add(GoogleClass(merchant_id=merchant.id, class_id="12.class-" + "f" * 32))
        db.add(
            GoogleClass(
                merchant_id=merchant.id,
                branch_id=existing[0].id,
                class_id="12.class-" + "e" * 32,
            )
        )
    async with (
        browser() as member,
        browser() as staff,
        browser() as support,
        browser() as employee,
    ):
        for client, account in (
            (staff, owner.username),
            (support, admin.username),
            (employee, "nearby-employee"),
        ):
            assert (await login(client, account)).status_code == 200
        enrolled = await member.post(
            f"{API}/public/customers/enroll/{existing[0].registration_code}",
            json={
                "full_name": "Location Member",
                "date_of_birth": "1990-02-28",
                "phone": "+12025550150",
            },
        )
        assert enrolled.status_code == 202
        path = f"{API}/public/customers/apple-wallet/{merchant.slug}"
        card = metadata(await member.post(path))
        assert len(card["locations"]) == 10 and card["maxDistance"] == 123
        assert card["locations"][0]["relevantText"] == "Shop zero"
        assert card["locations"][1]["relevantText"] == "Walkable Coffee is nearby."
        assert all(item["longitude"] == 35 for item in card["locations"])
        async with factory() as db:
            raw = await db.scalar(
                select(pass_locations(Merchant.id))
                .select_from(Merchant)
                .where(Merchant.id == merchant.id)
            )
            assert google_locations(raw)[0] == {"latitude": 31.0, "longitude": 35.0}
            assert not list(await db.scalars(select(WalletJob)))
        status_url = f"{API}/my/merchant/proximity"
        status = (await staff.get(status_url)).json()
        assert (
            status["google"]["resources"] == status["google"]["pending_resources"] == 2
        )
        assert status["configured_branches"] == 11 and status["omitted_branches"] == 1
        assert [
            UUID(item["branch_id"]) for item in status["selected_branches"]
        ] == configured_ids[:10]
        assert (
            status["apple"]["synchronized_locations"] is None
            and not status["google"]["working_hours_supported"]
        )
        assert (await employee.get(status_url)).status_code == 403
        support_url = f"{API}/merchants/{merchant.id}/proximity"
        assert (await support.get(support_url)).status_code == 200
        assert (await support.patch(support_url, json={})).status_code == 405
        assert (
            await support.patch(
                f"{API}/merchants/{merchant.id}/branches/{configured_ids[0]}",
                json={"proximity_enabled": False},
            )
        ).status_code == 403
        excluded = f"{API}/my/branches/{configured_ids[-1]}"
        # An enabled legacy branch needs a second coordinate before proximity edits.
        assert (await staff.patch(excluded, json={"latitude": 60})).status_code == 422
        assert (
            await staff.patch(
                excluded, json={"address_en": "Other address", "address_ar": "عنوان"}
            )
        ).status_code == 200
        async with factory() as db:
            assert not list(await db.scalars(select(WalletJob)))
        first = f"{API}/my/branches/{configured_ids[0]}"
        assert (
            await staff.patch(
                first,
                json={
                    "proximity_radius": 30,
                    "approach_locations": [{"latitude": 31.0001, "longitude": 35}],
                    "proximity_message_ar": "  ",
                    "proximity_message_en": "  ",
                },
            )
        ).status_code == 200
        async with factory() as db:
            jobs = list(await db.scalars(select(WalletJob)))
            assert len(jobs) == 3 and sum(job.pass_id is not None for job in jobs) == 1
        changed_branches = await asyncio.gather(
            staff.patch(first, json={"proximity_enabled": False}),
            staff.patch(
                excluded,
                json={
                    "latitude": 61,
                    "approach_locations": [{"latitude": 61.001, "longitude": 35}],
                },
            ),
        )
        assert [response.status_code for response in changed_branches] == [200, 200]
        changed = metadata(await member.post(path))
        assert (
            changed["serialNumber"] == card["serialNumber"]
            and changed["authenticationToken"] == card["authenticationToken"]
        )
        assert changed["locations"][-1]["latitude"] == 61
        async with factory() as db:
            jobs = list(await db.scalars(select(WalletJob)))
            assert len(jobs) == 3
            assert {job.google_class_id for job in jobs if job.google_class_id} == set(
                await db.scalars(
                    select(GoogleClass.id).where(GoogleClass.merchant_id == merchant.id)
                )
            )
            assert len(list(await db.scalars(select(WalletPass)))) == 1

        assert (
            await staff.patch(first, json={"google_proximity_enabled": True})
        ).status_code == 200
        separate = (await staff.get(status_url)).json()
        assert separate["omitted_branches"] == 0
        assert len(separate["selected_branches"]) == 11
        assert (
            separate["apple"]["selected_locations"]
            == separate["google"]["selected_locations"]
            == 10
        )
        async with factory() as db:
            google = await db.scalar(
                select(pass_locations(Merchant.id, google=True))
                .select_from(Merchant)
                .where(Merchant.id == merchant.id)
            )
            assert google_locations(google)[0]["latitude"] == 31
            assert all(row["latitude"] != 61 for row in google_locations(google))
        assert metadata(await member.post(path))["locations"][-1]["latitude"] == 61
        await support.put(
            f"{API}/merchants/{merchant.id}/status", json={"is_active": False}
        )
        pass_url = f"/apple-wallet/v1/passes/{card['passTypeIdentifier']}/{card['serialNumber']}"
        inactive = metadata(
            await member.get(
                pass_url,
                headers={"Authorization": f"ApplePass {card['authenticationToken']}"},
            )
        )
        assert inactive["voided"] and "locations" not in inactive
        async with factory() as db:
            jobs = list(await db.scalars(select(WalletJob)))
            assert len(jobs) == 3

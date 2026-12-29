import re
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.features.authorization.registry import ROLE_IDS, RoleName

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
PREVIOUS = "0003_merchant_tenancy"
HEAD = "0024_wallet_notification_title"


async def test_registration_codes_backfill_without_altering_branch_or_employee_identity(
    database, run_migration, sample_hash
):
    name, engine = database
    await run_migration(name, "upgrade", PREVIOUS)
    merchant_id, branch_one, branch_two, employee_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    async with engine.begin() as db:
        await db.execute(
            text(
                "INSERT INTO merchants (id, name, business_type, slug) VALUES (:id, 'Existing', 'Retail', 'existing')"
            ),
            {"id": merchant_id},
        )
        await db.execute(
            text(
                "INSERT INTO branches (id, merchant_id, name, address, is_active) "
                "VALUES (:id, :merchant, :name, 'Test Street', :active)"
            ),
            [
                {
                    "id": branch_one,
                    "merchant": merchant_id,
                    "name": "First",
                    "active": True,
                },
                {
                    "id": branch_two,
                    "merchant": merchant_id,
                    "name": "Second",
                    "active": False,
                },
            ],
        )
        await db.execute(
            text(
                "INSERT INTO users (id, username, full_name, email, password_hash, role_id, merchant_id, branch_id) "
                "VALUES (:id, 'fixture', 'Fixture', 'fixture@example.com', :password_hash, :role_id, :merchant, :branch)"
            ),
            {
                "id": employee_id,
                "password_hash": sample_hash,
                "role_id": ROLE_IDS[RoleName.EMPLOYEE],
                "merchant": merchant_id,
                "branch": branch_two,
            },
        )
    await run_migration(name, "upgrade", "head")
    await run_migration(name, "upgrade", "head")
    assert "No new upgrade operations" in await run_migration(name, "check")
    async with engine.begin() as db:
        rows = (
            (
                await db.execute(
                    text(
                        "SELECT id, name, is_active, registration_code FROM branches WHERE merchant_id = :id"
                    ),
                    {"id": merchant_id},
                )
            )
            .mappings()
            .all()
        )
        codes = {row["id"]: row["registration_code"] for row in rows}
        assert len(set(codes.values())) == 2 and all(
            re.fullmatch(r"[0-9a-f]{32}", code) for code in codes.values()
        )
        assert (
            next(row for row in rows if row["id"] == branch_two)["is_active"] is False
        )
        employee = (
            (
                await db.execute(
                    text("SELECT * FROM users WHERE id = :id"), {"id": employee_id}
                )
            )
            .mappings()
            .one()
        )
        assert (
            employee["merchant_id"] == merchant_id
            and employee["branch_id"] == branch_two
        )
        assert employee["password_hash"] == sample_hash
        await db.execute(
            text("UPDATE branches SET name = 'Renamed' WHERE id = :id"),
            {"id": branch_one},
        )
        assert (
            await db.scalar(
                text("SELECT registration_code FROM branches WHERE id = :id"),
                {"id": branch_one},
            )
            == codes[branch_one]
        )
    with pytest.raises(IntegrityError, match="Registration codes are permanent"):
        async with engine.begin() as db:
            await db.execute(
                text(
                    "UPDATE branches SET registration_code = repeat('f', 32) WHERE id = :id"
                ),
                {"id": branch_one},
            )
    failure = await run_migration(name, "downgrade", PREVIOUS, succeeds=False)
    assert "would discard registration links" in failure
    assert HEAD in await run_migration(name, "current")

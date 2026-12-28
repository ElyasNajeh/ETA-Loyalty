"""Seed the isolated Task 02 database for browser verification."""

import asyncio
from datetime import datetime, timedelta, timezone
from io import BytesIO
from uuid import uuid4

from PIL import Image
from sqlalchemy import text

from app.core.config import settings
from app.core.security import hash_password
from app.db.database import SessionLocal, engine
from app.features.branches.model import Branch
from app.features.merchants.model import Merchant
from app.features.subscriptions.model import CoveredBranch, Plan, Subscription
from app.features.users.model import EMPLOYEE_ROLE, OWNER_ROLE, SUPER_ADMIN_ROLE, User
import app.main  # noqa: F401 - Register the application's SQLAlchemy models.
from app.shared.images import write_image


async def seed():
    fixture_urls = {
        "development": "http://localhost:5173",
        "production": "https://127.0.0.1.nip.io:16443",
    }
    if settings.DATABASE_NAME != "auth_fixture" or settings.PUBLIC_BASE_URL != fixture_urls.get(settings.APP_ENV):
        raise RuntimeError("This seed requires the disposable auth_fixture database and a test URL.")
    async with SessionLocal.begin() as db:
        if await db.scalar(text("SELECT current_database()")) != "auth_fixture":
            raise RuntimeError("Database name mismatch.")
        password = await hash_password("Task 02 disposable password!")

        def user(name, role, *, active=True, merchant=None, branch=None):
            account = User(
                username=f"authfixture-{name}", full_name=f"Fixture {name}",
                email=f"fixture-{name}@example.test", password_hash=password, role_id=role,
                is_active=active, merchant_id=merchant.id if merchant else None,
                branch_id=branch.id if branch else None,
            )
            db.add(account)
            return account

        billing = user("admin", SUPER_ADMIN_ROLE)
        for name in ("rotation", "logout", "password", "all"):
            user(name, SUPER_ADMIN_ROLE)
        user("disabled", SUPER_ADMIN_ROLE, active=False)
        await db.flush()
        for name in ("active", "expired", "disabled-merchant", "disabled-branch", "uncovered", "quick-service", "birthday", "stamps"):
            merchant = Merchant(name=f"Fixture {name}", slug=f"authfixture-{name}", business_type="Retail",
                                is_active=name != "disabled-merchant")
            db.add(merchant)
            await db.flush()
            branch = Branch(merchant_id=merchant.id, name="Fixture branch", address="Fixture street",
                            is_active=name != "disabled-branch")
            db.add(branch)
            await db.flush()
            user(f"{name}-owner", OWNER_ROLE, merchant=merchant)
            user(f"{name}-employee", EMPLOYEE_ROLE, merchant=merchant, branch=branch)
            starts = datetime.now(timezone.utc) - timedelta(days=20 if name == "expired" else 1)
            period = Subscription(merchant_id=merchant.id, subscription_type=Plan.TRIAL, starts_at=starts,
                                  expires_at=starts + timedelta(days=14), branch_count=1, original_price=0,
                                  final_price=0, pricing_snapshot={"currency": "USD", "trial_days": 14},
                                  created_by=billing.id)
            db.add(period)
            await db.flush()
            if name == "uncovered":
                branch = Branch(merchant_id=merchant.id, name="Other fixture branch", address="Fixture street")
                db.add(branch)
                await db.flush()
            db.add(CoveredBranch(merchant_id=merchant.id, subscription_id=period.id, branch_id=branch.id))
            if name == "active":
                merchant.logo = f"{uuid4().hex}.png"
                output = BytesIO()
                Image.new("RGB", (24, 24), "green").save(output, format="PNG")
                write_image("merchant-logos", merchant.id, merchant.logo, output.getvalue())
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed())

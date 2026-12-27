import asyncio
import os
import sys
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.fixture
def config_data() -> dict[str, str]:
    return {
        "APP_NAME": "LoyaltySaaS test",
        "APP_ENV": "test",
        "DATABASE_HOST": "localhost",
        "DATABASE_PORT": "5432",
        "DATABASE_USER": "test",
        "DATABASE_PASSWORD": "disposable-db",
        "DATABASE_NAME": "test",
        "REDIS_URL": "redis://localhost:6379/0",
        "SECRET_KEY": "synthetic-jwt-key-for-unit-tests-only",
        "ACCESS_TOKEN_EXPIRE_MINUTES": "30",
        "REFRESH_TOKEN_EXPIRE_DAYS": "1",
    }


def pytest_configure() -> None:
    if os.environ.get("LOYALTYSAAS_RUN_INTEGRATION") == "1":
        if os.environ.get("APP_ENV") != "test":
            raise pytest.UsageError(
                "Integration tests require APP_ENV=test and disposable services."
            )
        return
    # Override the local dotenv before test modules import application settings.
    os.environ.update(
        {
            "APP_NAME": "LoyaltySaaS test",
            "APP_ENV": "test",
            "DATABASE_HOST": "localhost",
            "DATABASE_PORT": "5432",
            "DATABASE_USER": "test",
            "DATABASE_PASSWORD": "disposable-db",
            "DATABASE_NAME": "test",
            "REDIS_URL": "redis://localhost:6379/0",
            "SECRET_KEY": "synthetic-jwt-key-for-unit-tests-only",
            "ACCESS_TOKEN_EXPIRE_MINUTES": "30",
            "REFRESH_TOKEN_EXPIRE_DAYS": "1",
            "CORS_ORIGINS": "http://localhost:5173",
            "COOKIE_SECURE": "false",
            "COOKIE_SAMESITE": "strict",
            "APPLE_WALLET_ENABLED": "false",
            "APPLE_APNS_ENABLED": "false",
            "GOOGLE_WALLET_ENABLED": "false",
        }
    )


@pytest_asyncio.fixture
async def database():
    if os.environ.get("LOYALTYSAAS_RUN_INTEGRATION") != "1":
        pytest.skip("requires disposable PostgreSQL")
    name = f"loyalty_task04_test_{uuid4().hex}"
    from app.core.config import settings

    origin = settings.DATABASE_URL
    maintenance = create_async_engine(
        origin.set(database="postgres"),
        isolation_level="AUTOCOMMIT",
        hide_parameters=True,
    )
    created = False
    try:
        async with maintenance.connect() as connection:
            await connection.execute(text(f'CREATE DATABASE "{name}"'))
            created = True
        engine = create_async_engine(origin.set(database=name), hide_parameters=True)
        try:
            yield name, engine
        finally:
            await engine.dispose()
    finally:
        try:
            if created:
                async with maintenance.connect() as connection:
                    await connection.execute(text(f'DROP DATABASE "{name}"'))
        finally:
            await maintenance.dispose()


@pytest_asyncio.fixture
async def redis(monkeypatch):
    if os.environ.get("LOYALTYSAAS_RUN_INTEGRATION") != "1":
        pytest.skip("requires disposable Redis")
    from app.core import redis as redis_config
    from app.core.redis import create_redis
    from app.features.auth import rate_limit

    prefix = f"loyaltysaas:test:{uuid4().hex}"
    monkeypatch.setattr(rate_limit, "_KEY_PREFIX", prefix)
    monkeypatch.setattr(redis_config, "_COUNTER_PREFIX", f"{prefix}:customers")
    async with create_redis() as client:
        try:
            yield client
        finally:
            keys = [key async for key in client.scan_iter(match=f"{prefix}:*")]
            if keys:
                await client.delete(*keys)


async def alembic(name: str, *args: str, succeeds: bool = True) -> str:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "alembic",
        *args,
        env={**os.environ, "DATABASE_NAME": name},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=30)
    except TimeoutError:
        process.kill()
        await process.communicate()
        raise
    result = output.decode()
    assert (process.returncode == 0) is succeeds, result
    return result


@pytest.fixture
def run_migration():
    return alembic


@pytest_asyncio.fixture
async def factory(database):
    name, engine = database
    await alembic(name, "upgrade", "head")
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest_asyncio.fixture
async def browser(factory, redis):
    from app.core.config import settings
    from app.db.database import get_db
    from app.core.redis import get_redis
    from app.main import app

    async def get_session():
        async with factory() as db:
            yield db

    app.dependency_overrides[get_db] = get_session
    app.dependency_overrides[get_redis] = lambda: redis

    def new_client():
        return AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://localhost",
            headers={"Origin": settings.cors_origins[0]},
        )

    try:
        async with app.router.lifespan_context(app):
            yield new_client
    finally:
        app.dependency_overrides.clear()


@pytest.fixture(scope="session")
def sample_hash():
    from argon2 import PasswordHasher

    return PasswordHasher(memory_cost=8192, parallelism=1).hash("initial test password")


@pytest.fixture
def cover_trial_branches():
    from sqlalchemy import func, select

    from app.features.subscriptions.model import CoveredBranch, Plan, Subscription

    async def cover(db, merchant_id, branches):
        period = await db.scalar(
            select(Subscription).where(
                Subscription.merchant_id == merchant_id,
                Subscription.subscription_type == Plan.TRIAL,
                Subscription.expires_at > func.statement_timestamp(),
            )
        )
        assert period is not None
        period.branch_count += len(branches)
        await db.flush()
        db.add_all(
            CoveredBranch(
                merchant_id=merchant_id, subscription_id=period.id, branch_id=branch.id
            )
            for branch in branches
        )

    return cover


@pytest.fixture
def make_tenant(factory, sample_hash):
    from datetime import datetime, timedelta, timezone

    from app.features.branches.model import Branch
    from app.features.merchants.model import Merchant
    from app.features.subscriptions.model import CoveredBranch, Plan, Subscription
    from app.features.users.model import SUPER_ADMIN_ROLE, User

    async def create(name="Test Merchant", *, subscribed=True):
        merchant = Merchant(
            id=uuid4(), name=name, slug=f"fixture-{uuid4().hex}", business_type="Retail"
        )
        branches = [
            Branch(
                merchant_id=merchant.id,
                name=f"Branch {number}",
                address=f"{number} Test Street",
                created_at=datetime.now(timezone.utc) + timedelta(microseconds=number),
            )
            for number in (1, 2)
        ]
        async with factory.begin() as db:
            db.add(merchant)
            await db.flush()
            db.add_all(branches)
            if subscribed:
                fixture_id = uuid4().hex
                admin = User(
                    username=f"billing-fixture-{fixture_id}",
                    full_name="Billing Fixture",
                    email=f"{fixture_id}@example.test",
                    password_hash=sample_hash,
                    role_id=SUPER_ADMIN_ROLE,
                )
                db.add(admin)
                await db.flush()
                now = datetime.now(timezone.utc) - timedelta(seconds=1)
                period = Subscription(
                    merchant_id=merchant.id,
                    subscription_type=Plan.TRIAL,
                    starts_at=now,
                    expires_at=now + timedelta(days=14),
                    branch_count=len(branches),
                    original_price=0,
                    final_price=0,
                    pricing_snapshot={"currency": "USD", "trial_days": 14},
                    created_by=admin.id,
                )
                db.add(period)
                await db.flush()
                db.add_all(
                    CoveredBranch(
                        merchant_id=merchant.id,
                        subscription_id=period.id,
                        branch_id=branch.id,
                    )
                    for branch in branches
                )
        return merchant, branches

    return create


@pytest.fixture
def make_user(factory, sample_hash, make_tenant):
    from app.features.authorization.registry import ROLE_IDS, RoleName
    from app.features.users.model import User
    from app.features.users.schema import normalize_username

    async def create(
        username, *, role=RoleName.EMPLOYEE, active=True, tenant=None, branch_index=0
    ):
        merchant_id, branch_id = None, None
        if role != RoleName.SUPER_ADMIN:
            merchant, branches = tenant if tenant is not None else await make_tenant()
            merchant_id = merchant.id
            if role == RoleName.EMPLOYEE:
                branch_id = branches[branch_index].id
        user = User(
            username=normalize_username(username),
            full_name="Test User",
            email=f"{uuid4().hex}@example.com",
            password_hash=sample_hash,
            role_id=ROLE_IDS[role],
            is_active=active,
            merchant_id=merchant_id,
            branch_id=branch_id,
        )
        async with factory.begin() as db:
            db.add(user)
        return user

    return create


@pytest.fixture
def login():
    async def sign_in(client, username, password="initial test password"):
        return await client.post(
            "/api/v1/auth/login", json={"username": username, "password": password}
        )

    return sign_in

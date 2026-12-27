import asyncio
import logging

from alembic import context
from sqlalchemy import Connection, text

from app.db.database import Base, engine
from app.features.audit.model import AuditLog
from app.features.auth.model import AuthSession, EmailChangeChallenge
from app.features.authorization.model import Permission, Role, UserPermission
from app.features.branches.model import Branch
from app.features.customers.model import Customer, CustomerRecoveryToken
from app.features.loyalty.model import (
    CustomerBranchBalance,
    LoyaltySettings,
    LoyaltyTransaction,
    LoyaltyTransactionAllocation,
)
from app.features.merchants.model import Merchant
from app.features.marketing.model import Campaign, CampaignRecipient
from app.features.rewards.model import Reward
from app.features.subscriptions.model import (
    CoveredBranch,
    Payment,
    Subscription,
    SubscriptionSettings,
)
from app.features.users.model import User
from app.features.wallet.model import (
    CardDesign,
    GoogleClass,
    GoogleObject,
    WalletDevice,
    WalletJob,
    WalletPass,
    WalletRegistration,
)

# Imports register the complete set of foundation models before comparison.
target_metadata = Base.metadata
assert all(
    model.metadata is target_metadata
    for model in (
        User,
        AuthSession,
        EmailChangeChallenge,
        Role,
        Permission,
        UserPermission,
        Merchant,
        Branch,
        Customer,
        CustomerRecoveryToken,
        AuditLog,
        LoyaltySettings,
        LoyaltyTransaction,
        Reward,
        CustomerBranchBalance,
        LoyaltyTransactionAllocation,
        CardDesign,
        WalletDevice,
        WalletJob,
        WalletPass,
        WalletRegistration,
        GoogleClass,
        GoogleObject,
        Campaign,
        CampaignRecipient,
        SubscriptionSettings,
        Subscription,
        CoveredBranch,
        Payment,
    )
)
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")


def run_migrations(connection: Connection) -> None:
    try:
        with connection.begin():
            connection.execute(text("SET lock_timeout = '10s'"))
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
    finally:
        if connection.in_transaction():
            connection.rollback()
        with connection.begin():
            connection.execute(text("SELECT pg_advisory_unlock(178128391, 1)"))
            connection.execute(text("RESET lock_timeout"))


async def run_online() -> None:
    try:
        async with engine.connect() as connection:
            # Concurrent index builds must not wait on the transaction of a queued migrator.
            async with asyncio.timeout(10):
                while True:
                    async with connection.begin():
                        locked = await connection.scalar(
                            text("SELECT pg_try_advisory_lock(178128391, 1)")
                        )
                    if locked:
                        break
                    await asyncio.sleep(0.1)
            await connection.run_sync(run_migrations)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    context.configure(
        dialect_name="postgresql", target_metadata=target_metadata, literal_binds=True
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(run_online())

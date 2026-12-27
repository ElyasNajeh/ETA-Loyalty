from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings


class Base(DeclarativeBase):
    pass


engine = create_async_engine(
    settings.DATABASE_URL,
    pool_pre_ping=True,
    pool_timeout=5,
    connect_args={"timeout": 5, "server_settings": {"timezone": "UTC"}},
    hide_parameters=True,
)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def runtime_role_is_restricted(connection: AsyncConnection) -> bool:
    return bool(
        await connection.scalar(
            text("""
        SELECT NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls
            OR has_database_privilege(current_database(), 'CREATE')
            OR has_schema_privilege('public', 'CREATE')
            OR EXISTS (
                SELECT 1 FROM pg_roles privileged
                WHERE privileged.rolname IN ('pg_read_all_data', 'pg_write_all_data', 'pg_maintain',
                    'pg_read_server_files', 'pg_write_server_files', 'pg_execute_server_program', 'pg_signal_backend')
                  AND pg_has_role(privileged.oid, 'MEMBER')
            )
            OR EXISTS (
                SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'S', 'v', 'm')
                  AND (pg_has_role(c.relowner, 'MEMBER') OR
                       (c.relkind IN ('r', 'p') AND has_table_privilege(c.oid, 'TRUNCATE, TRIGGER')))
            ))
        FROM pg_roles WHERE rolname = current_user
    """)
        )
    )


async def verify_runtime_role() -> None:
    if settings.APP_ENV == "production":
        async with engine.connect() as connection:
            if not await runtime_role_is_restricted(connection):
                raise RuntimeError(
                    "Production requires a restricted database runtime role. See the deployment instructions."
                )


async def get_db() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


DB = Annotated[AsyncSession, Depends(get_db)]

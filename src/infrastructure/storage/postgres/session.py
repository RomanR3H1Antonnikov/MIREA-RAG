from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from sqlalchemy import event

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.infrastructure.storage.postgres.settings import PostgresSettings

_settings = PostgresSettings()
engine = create_async_engine(_settings.database_url, pool_size=5, max_overflow=2, pool_timeout=5,
                             connect_args={"timeout": 5, "command_timeout": 10})
_session_factory = async_sessionmaker(engine, expire_on_commit=False)


@event.listens_for(engine.sync_engine, "connect")
def check_application_login(connection, _record):
    """Reject an owner URL even if supplied by an old environment file."""
    cursor = connection.cursor()
    try:
        cursor.execute("""
            SELECT current_user = 'neuroguide_app'
              AND NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)
              AND NOT has_schema_privilege('public', 'CREATE')
              AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member=r.oid)
            FROM pg_roles r WHERE rolname=current_user
        """)
        if not cursor.fetchone()[0]:
            raise RuntimeError("Use the restricted neuroguide_app database login")
    finally:
        cursor.close()
        connection.rollback()


@asynccontextmanager
async def get_session() -> AsyncIterator[AsyncSession]:
    async with _session_factory() as session:
        async with session.begin():
            yield session

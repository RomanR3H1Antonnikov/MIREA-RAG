from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.infrastructure.storage.postgres.settings import PostgresSettings

_settings = PostgresSettings()
engine = create_async_engine(_settings.database_url, pool_size=5, max_overflow=2, pool_timeout=5,
                             connect_args={"timeout": 5, "command_timeout": 10})
_session_factory = async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def get_session() -> AsyncIterator[AsyncSession]:
    async with _session_factory() as session:
        async with session.begin():
            yield session

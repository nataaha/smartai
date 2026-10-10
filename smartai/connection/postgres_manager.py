"""PostgreSQL access for the relational parts of the platform (the form engine).

One engine and one session factory per process, created in `lifespan` and closed
on shutdown. Request handlers take a session from :meth:`PostgreSQLManager.session`.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator, Callable, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from smartai.core.settings import PostgresSettings

logger = logging.getLogger(__name__)


class PostgreSQLManager:
    def __init__(
        self,
        settings: Optional[PostgresSettings] = None,
        *,
        engine: Optional[AsyncEngine] = None,
    ) -> None:
        self._settings = settings or PostgresSettings()
        # Creating an engine opens no connection; that happens on first use.
        self.engine: AsyncEngine = engine or create_async_engine(
            self._settings.sqlalchemy_url,
            echo=self._settings.echo,
            pool_pre_ping=True,
        )
        self._sessions = async_sessionmaker(self.engine, class_=AsyncSession, expire_on_commit=False)

    async def ensure_database(self) -> None:
        """Create the PostgreSQL database if it does not exist (other backends: no-op).

        Done from the `postgres` maintenance database, as `CREATE DATABASE` cannot
        run inside a transaction or against the database being created.
        """
        url = self.engine.url
        if url.get_backend_name() != "postgresql" or not url.database:
            return
        admin = create_async_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
        try:
            async with admin.connect() as conn:
                exists = await conn.scalar(
                    text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": url.database}
                )
                if not exists:
                    quoted = '"' + url.database.replace('"', '""') + '"'
                    await conn.execute(text(f"CREATE DATABASE {quoted}"))
                    logger.info("created PostgreSQL database %s", url.database)
        finally:
            await admin.dispose()

    async def init_db(
        self,
        *upgrades: Callable[[Connection], None],
        prepare: Sequence[Callable[[Connection], None]] = (),
    ) -> None:
        """Create the database and the tables of every SQLModel imported so far, if
        missing, then run `upgrades` (idempotent schema changes to tables that
        already existed). `prepare` runs before the tables are created (renames)."""
        await self.ensure_database()
        async with self.engine.begin() as conn:
            for step in prepare:
                await conn.run_sync(step)
            await conn.run_sync(SQLModel.metadata.create_all)
            for upgrade in upgrades:
                await conn.run_sync(upgrade)

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """A session that is rolled back if the block raises. Commit explicitly."""
        async with self._sessions() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise

    async def close(self) -> None:
        await self.engine.dispose()

"""Importing the `dhis2.sources` config entries as DHIS2 connections (SQLite stands in for Postgres)."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel import select

from smartai.connection.postgres_manager import PostgreSQLManager
from smartai.connectors.dhis2.models import Dhis2ConnectionSpec
from smartai.core.security.secrets import SecretBox
from smartai.core.settings import Settings
from smartai.server.connections.models import DataConnection, rename_legacy_connection_tables, upgrade_connection_tables
from smartai.server.connections.seed import seed_dhis2_connections

KEY = "pZ0n1pXc8f6Jt0Hn4mI4w2Zz7Z3m2y9u8yq6yQyq2bU="


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def pg(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'seed.db'}", poolclass=NullPool)
    manager = PostgreSQLManager(engine=engine)
    run(manager.init_db())
    yield manager
    run(manager.close())


async def rows(pg: PostgreSQLManager) -> list[DataConnection]:
    async with pg.session() as session:
        return list((await session.exec(select(DataConnection))).all())


async def legacy(source_id: str) -> dict[str, str]:
    return {"data": "2026-09-29T10:15:00.000"} if source_id == "default" else {}


def test_the_legacy_flat_config_becomes_one_dhis2_connection(pg):
    settings = Settings(
        dhis2={"url": "https://dhis.example.test", "username": "admin", "password": "district", "overlap_seconds": 120}
    )
    box = SecretBox(KEY)
    assert run(seed_dhis2_connections(pg, settings, box, legacy)) == ["default"]

    (row,) = run(rows(pg))
    assert (row.name, row.type, row.organization, row.status) == ("DHIS2 connection", "dhis2", None, "active")
    spec = Dhis2ConnectionSpec.model_validate(row.spec)
    assert (spec.source_id, spec.url, spec.username, spec.overlap_seconds) == (
        "default", "https://dhis.example.test", "admin", 120)
    assert spec.streams.intervals() == {"data": 15, "tracker": 15, "metadata": 360}
    assert box.decrypt(row.secret_encrypted) == "district"
    assert row.watermarks == {"data": "2026-09-29T10:15:00.000"}
    assert row.interval_minutes == 15

    # Idempotent: an existing connection (maybe edited in the web app) is left alone.
    assert run(seed_dhis2_connections(pg, settings, box, legacy)) == []
    assert len(run(rows(pg))) == 1


def test_several_sources_are_named_apart_and_mongo_trouble_is_not_fatal(pg):
    settings = Settings(
        dhis2={
            "sources": [
                {"id": "ug", "url": "https://ug.example.test", "username": "u", "password": "p", "tracker_interval": 0},
                {"id": "ke", "url": "https://ke.example.test", "username": "k", "password": "q"},
            ]
        }
    )

    async def broken(source_id: str) -> dict[str, str]:
        raise ConnectionError("mongo down")

    assert run(seed_dhis2_connections(pg, settings, SecretBox(KEY), broken)) == ["ug", "ke"]
    names = sorted(row.name for row in run(rows(pg)))
    assert names == ["DHIS2 connection (ke)", "DHIS2 connection (ug)"]
    ug = next(row for row in run(rows(pg)) if row.spec["source_id"] == "ug")
    assert ug.spec["streams"]["tracker"] == 0 and ug.watermarks is None


def test_seeding_can_be_turned_off(pg):
    settings = Settings(dhis2={"url": "https://dhis.example.test", "seed_connections": False})
    assert run(seed_dhis2_connections(pg, settings, SecretBox(KEY))) == []
    assert run(rows(pg)) == []


def test_an_older_database_gets_the_new_columns(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'old.db'}", poolclass=NullPool)

    async def go():
        async with engine.begin() as conn:
            await conn.execute(text("CREATE TABLE http_connections (id CHAR(32) PRIMARY KEY, name VARCHAR)"))
            await conn.execute(text("INSERT INTO http_connections (id, name) VALUES ('a', 'old')"))
            await conn.execute(text("CREATE TABLE http_connection_runs (id CHAR(32) PRIMARY KEY)"))
            await conn.run_sync(rename_legacy_connection_tables)
            await conn.run_sync(rename_legacy_connection_tables)  # idempotent
            await conn.run_sync(upgrade_connection_tables)
            await conn.run_sync(upgrade_connection_tables)  # idempotent
            row = (await conn.execute(text("SELECT type, watermarks, usage, search_index FROM connections"))).one()
            await conn.execute(text("SELECT stream FROM connection_runs"))
        await engine.dispose()
        return row

    assert tuple(run(go())) == ("http", None, "pull", 0)

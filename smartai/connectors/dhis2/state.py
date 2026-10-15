"""The DHIS2 watermarks of earlier versions, kept in MongoDB — read only.

DHIS2 connections now keep their watermarks in Postgres (`http_connections.watermarks`).
This is only read when a `dhis2.sources` config entry is imported as a DHIS2
connection (`smartai.server.connections.seed`), so it resumes where the old
ingestion stopped. One document per `(source_id, stream)`::

    {"_id": "uganda:data", "source_id": "uganda", "stream": "data",
     "watermark": "2026-09-29T10:15:00.000", ...}     # DHIS2 server-local time
"""

from __future__ import annotations

from typing import Any, Optional

from pymongo import AsyncMongoClient

from smartai.connectors.dhis2.models import STREAMS
from smartai.core.settings import MongoSettings, get_base_settings


def _mongo_client(db: MongoSettings) -> tuple[AsyncMongoClient, str]:
    """A bare client from the `database:` config section (no Beanie models)."""
    client = AsyncMongoClient(
        host=db.url,
        port=db.port,
        username=db.user or "admin",
        password=db.password or "",
        authSource=db.auth_source or "admin",
        serverSelectionTimeoutMS=5000,
        **(db.options or {}),
    )
    return client, db.db_name


class LegacyStateStore:
    """Read the per-source watermarks the config-driven ingestion left behind.

    :param collection: an async Mongo collection; by default the one named by
        `dhis2.state_collection` in the app database, connected on first use.
    """

    def __init__(self, collection: Any = None) -> None:
        self._collection = collection
        self._client: Optional[AsyncMongoClient] = None

    def _get_collection(self) -> Any:
        if self._collection is None:
            settings = get_base_settings()
            self._client, db_name = _mongo_client(settings.database)
            self._collection = self._client[db_name][settings.dhis2.state_collection]
        return self._collection

    @staticmethod
    def key(source_id: str, stream: str) -> str:
        return f"{source_id}:{stream}"

    async def watermarks(self, source_id: str) -> dict[str, str]:
        """`{stream: watermark}` of the streams the source had synced (none without MongoDB)."""
        if self._collection is None and get_base_settings().database is None:
            return {}
        found: dict[str, str] = {}
        for stream in STREAMS:
            document = await self._get_collection().find_one({"_id": self.key(source_id, stream)})
            if document and document.get("watermark"):
                found[stream] = document["watermark"]
        return found

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None
            self._collection = None

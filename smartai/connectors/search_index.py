"""Connection metadata in Typesense, for fast typo-tolerant lookups in form fields.

Connections with `search_index` on have their metadata rows (DHIS2 org units,
data elements, an HTTP connection's lookup list, ...) mirrored into one
Typesense collection (`connections.search_collection`), one document per
`(connection_id, resource, id)`. The pipelines feed it with
:class:`TypesenseIndexSink` as rows stream in; `POST /connections/{id}/reindex`
rebuilds a connection's documents from ClickHouse.

The synchronous `typesense.Client` is used throughout: the sink runs in a
QuixStreams thread, and the API calls these helpers through `asyncio.to_thread`.
"""

from __future__ import annotations

import logging
from typing import Any, Iterable, Optional

import typesense
from quixstreams.sinks.base import BatchingSink, SinkBatch

from smartai.core.settings import SearchSettings

logger = logging.getLogger(__name__)

__all__ = (
    "COLLECTION_FIELDS",
    "TypesenseIndexSink",
    "delete_connection",
    "document_id",
    "ensure_collection",
    "index_rows",
    "search",
    "search_document",
    "typesense_client",
)

COLLECTION_FIELDS: list[dict[str, Any]] = [
    {"name": "connection_id", "type": "string", "facet": True},
    {"name": "resource", "type": "string", "facet": True},
    {"name": "record_id", "type": "string"},
    {"name": "name", "type": "string"},
    {"name": "code", "type": "string", "optional": True},
    {"name": "parent_id", "type": "string", "optional": True, "facet": True},
    {"name": "path", "type": "string", "optional": True},
    {"name": "level", "type": "int32", "optional": True},
]


def typesense_client(settings: SearchSettings, timeout: Optional[float] = None) -> typesense.Client:
    return typesense.Client(
        {
            "nodes": [{"host": settings.host, "port": settings.port, "protocol": settings.protocol}],
            "api_key": settings.api_key or "",
            "connection_timeout_seconds": timeout or settings.connection_timeout_seconds,
        }
    )


def ensure_collection(client: typesense.Client, name: str) -> None:
    try:
        client.collections[name].retrieve()
    except typesense.exceptions.ObjectNotFound:
        client.collections.create({"name": name, "fields": COLLECTION_FIELDS})


def document_id(connection_id: str, resource: str, record_id: str) -> str:
    return f"{connection_id}:{resource}:{record_id}"


def search_document(row: dict[str, Any]) -> dict[str, Any]:
    """A normalised metadata row (see `smartai.connectors.tables`) as a document."""
    return {
        "id": document_id(row["connection_id"], row["resource"], str(row["id"])),
        "connection_id": row["connection_id"],
        "resource": row["resource"],
        "record_id": str(row["id"]),
        "name": str(row.get("name") or row["id"]),
        "code": str(row.get("code") or ""),
        "parent_id": str(row.get("parent_id") or ""),
        "path": str(row.get("path") or ""),
        "level": int(row.get("level") or 0),
    }


def index_rows(client: typesense.Client, collection: str, rows: Iterable[dict[str, Any]]) -> int:
    """Upsert metadata rows; deleted ones are removed. Returns the documents written."""
    upserts: list[dict[str, Any]] = []
    for row in rows:
        if row.get("deleted"):
            try:
                client.collections[collection].documents[
                    document_id(row["connection_id"], row["resource"], str(row["id"]))
                ].delete()
            except typesense.exceptions.ObjectNotFound:
                pass
        else:
            upserts.append(search_document(row))
    if not upserts:
        return 0
    results = client.collections[collection].documents.import_(upserts, {"action": "upsert"})
    failed = [r for r in results if not r.get("success")]
    if failed:
        logger.warning("%s of %s documents not indexed: %s", len(failed), len(upserts), failed[0].get("error"))
    return len(upserts) - len(failed)


def _filter_value(value: str) -> str:
    return "`" + value.replace("`", "") + "`"


def search(
    client: typesense.Client,
    collection: str,
    connection_id: str,
    resource: str,
    q: str,
    limit: int,
    *,
    ids: Optional[list[str]] = None,
    parent_id: Optional[str] = None,
) -> list[dict[str, Any]]:
    """The documents of one connection resource matching `q` (or with these ids)."""
    filters = [f"connection_id:={_filter_value(connection_id)}", f"resource:={_filter_value(resource)}"]
    if ids:
        filters.append(f"record_id:[{', '.join(_filter_value(i) for i in ids)}]")
    if parent_id:
        filters.append(f"parent_id:={_filter_value(parent_id)}")
    result = client.collections[collection].documents.search(
        {
            "q": q or "*",
            "query_by": "name,code,record_id",
            "filter_by": " && ".join(filters),
            "per_page": limit,
            "prefix": "true",
            "num_typos": 1,
        }
    )
    return [hit["document"] for hit in result.get("hits", [])]


def delete_connection(client: typesense.Client, collection: str, connection_id: str) -> None:
    try:
        client.collections[collection].documents.delete({"filter_by": f"connection_id:={_filter_value(connection_id)}"})
    except typesense.exceptions.ObjectNotFound:
        pass


class TypesenseIndexSink(BatchingSink):
    """Index the metadata rows of the batch (those flagged `index`)."""

    def __init__(self, settings: SearchSettings, collection: str) -> None:
        super().__init__()
        self._settings = settings
        self._collection = collection
        self._client: Optional[typesense.Client] = None

    def _get_client(self) -> typesense.Client:
        if self._client is None:
            self._client = typesense_client(self._settings, timeout=30)
            ensure_collection(self._client, self._collection)
        return self._client

    def setup(self) -> None:
        try:
            self._get_client()
        except Exception as exc:
            # Indexing waits for Typesense; the ClickHouse sinks carry on.
            logger.warning("typesense not reachable yet: %s", exc)
            self._client = None

    def write(self, batch: SinkBatch) -> None:
        rows = [item.value for item in batch if isinstance(item.value, dict) and item.value.get("id")]
        if not rows:
            return
        try:
            written = index_rows(self._get_client(), self._collection, rows)
        except Exception as exc:
            # Never hold up the ClickHouse sinks for the index: these rows are in
            # ClickHouse, and `POST /connections/{id}/reindex` rebuilds from there.
            logger.error("could not index %s rows in typesense (reindex to catch up): %s", len(rows), exc)
            self._client = None
            return
        logger.info("indexed %s rows in typesense collection %s", written, self._collection)

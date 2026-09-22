"""QuixStreams batching sinks that append Kafka records to Iceberg tables on S3.

`BatchingSink` accumulates records per topic-partition and hands the sink a
`SinkBatch` on every checkpoint, so batching/flush cadence is controlled by the
`Application`'s `commit_interval`/`commit_every` — not by constructor arguments.
Each `write()` call is one Iceberg append, i.e. one snapshot.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

import pyarrow as pa
from pyiceberg.catalog import Catalog
from pyiceberg.exceptions import NamespaceAlreadyExistsError, NoSuchTableError, ServerError
from pyiceberg.schema import Schema
from pyiceberg.table import Table
from quixstreams.sinks.base import BatchingSink, SinkBatch

from smartai.server.lakehouse.schema import CAPTURE_TABLE_SPEC, IcebergTableSpec

logger = logging.getLogger(__name__)


def align_table_schema(table: Table, schema: Schema) -> Table:
    """Add to `table` any column `schema` declares and the table does not have.

    A table created by an earlier release keeps that release's columns, so a new
    field would otherwise make every append fail on a schema mismatch. Iceberg
    only allows *optional* columns to be added, which is what `union_by_name`
    does here; rows already written read the new column back as null.
    """
    missing = {f.name for f in schema.fields} - {f.name for f in table.schema().fields}
    if not missing:
        return table
    logger.info("adding column(s) %s to %s", ", ".join(sorted(missing)), table.name())
    with table.update_schema() as update:
        update.union_by_name(schema)
    return table


def _is_s3_redirect(exc: Exception) -> bool:
    """AWS S3's 301 PermanentRedirect, as relayed by the REST catalog server."""
    message = str(exc)
    return "Status Code: 301" in message or "must be addressed using the specified endpoint" in message


class IcebergBatchingSink(BatchingSink):
    """Append batched Kafka records to an Iceberg table via a REST catalog.

    :param catalog: a PyIceberg catalog (Gravitino's Iceberg REST endpoint).
    :param namespace: Iceberg namespace, e.g. ``bronze``.
    :param table_name: Iceberg table name.
    :param table_spec: schema/partitioning/coercion bundle for the table.
    :param chunk_size: max rows per Iceberg append; larger batches are split.
    :param create_if_missing: create namespace/table when absent. Gravitino owns
        the metadata, so leave this on only for the pipeline that bootstraps it.
    """

    def __init__(
        self,
        catalog: Catalog,
        namespace: str,
        table_name: str,
        table_spec: IcebergTableSpec = CAPTURE_TABLE_SPEC,
        chunk_size: int = 5_000,
        create_if_missing: bool = True,
        location: Optional[str] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.catalog = catalog
        self.namespace = namespace
        self.table_name = table_name
        self.table_spec = table_spec
        self.chunk_size = max(1, chunk_size)
        self.create_if_missing = create_if_missing
        self.location = location
        self._table: Optional[Table] = None
        self._arrow_schema: Optional[pa.Schema] = None

    @property
    def identifier(self) -> tuple[str, str]:
        return (self.namespace, self.table_name)

    # ── lifecycle ────────────────────────────────────────────────────────────

    def setup(self) -> None:
        """Resolve (and optionally create) the table once, at pipeline start."""
        self._arrow_schema = self.table_spec.arrow_schema
        self._table = self._load_or_create_table()

    def _load_or_create_table(self) -> Table:
        try:
            return align_table_schema(
                self.catalog.load_table(self.identifier), self.table_spec.iceberg_schema
            )
        except NoSuchTableError:
            if not self.create_if_missing:
                raise
            try:
                self.catalog.create_namespace(self.namespace)
            except NamespaceAlreadyExistsError:
                pass
            logger.info("creating iceberg table %s.%s", self.namespace, self.table_name)
            kwargs: dict[str, Any] = {}
            if self.location:
                kwargs["location"] = self.location
            try:
                return self.catalog.create_table(
                    identifier=self.identifier,
                    schema=self.table_spec.iceberg_schema,
                    partition_spec=self.table_spec.partition_spec,
                    **kwargs,
                )
            except ServerError as exc:
                if _is_s3_redirect(exc):
                    raise RuntimeError(
                        f"creating {self.namespace}.{self.table_name} failed: the Iceberg "
                        "REST server's S3 client is using the wrong region/endpoint for "
                        "the warehouse bucket. Set s3-region on the REST server to the "
                        "bucket's region and drop s3-endpoint/s3-path-style-access when "
                        "the warehouse is on AWS S3."
                    ) from exc
                raise

    @property
    def table(self) -> Table:
        if self._table is None:
            self.setup()
        assert self._table is not None
        return self._table

    # ── write path ───────────────────────────────────────────────────────────

    def _to_arrow(self, rows: list[dict[str, Any]]) -> Optional[pa.Table]:
        """Coerce rows onto the table schema, dropping (and logging) bad records.

        A record that can never be written must not fail the whole batch: the
        offset would never be committed and the pipeline would crash-loop on it.
        """
        required = [f.name for f in self.table_spec.iceberg_schema.fields if f.required]
        coerced: list[dict[str, Any]] = []
        for row in rows:
            try:
                out = self.table_spec.coerce(row)
                missing = [name for name in required if out.get(name) is None]
                if missing:
                    raise ValueError(f"missing required field(s): {', '.join(missing)}")
            except Exception as exc:
                logger.error(
                    "dropping record %r for %s.%s: %s",
                    row.get(self.table_spec.key_field),
                    self.namespace,
                    self.table_name,
                    exc,
                )
                continue
            coerced.append(out)
        if not coerced:
            return None
        if self._arrow_schema is None:
            self._arrow_schema = self.table_spec.arrow_schema
        return pa.Table.from_pylist(coerced, schema=self._arrow_schema)

    @staticmethod
    def _rows(items) -> list[dict[str, Any]]:
        """Unwrap `SinkItem`s into decoded JSON payloads."""
        rows: list[dict[str, Any]] = []
        for item in items:
            value = item.value
            if isinstance(value, dict):
                rows.append(value)
            else:
                logger.warning("skipping non-object record: %r", value)
        return rows

    def write(self, batch: SinkBatch) -> None:
        """Called by the Application on every checkpoint commit."""
        table = self.table
        total = 0
        for chunk in batch.iter_chunks(self.chunk_size):
            rows = self._rows(chunk)
            arrow = self._to_arrow(rows) if rows else None
            if arrow is None:
                continue
            table.append(arrow)
            total += arrow.num_rows

        if not total:
            return

        snapshot = table.current_snapshot()
        logger.info(
            "appended %s record(s) from %s[%s] to %s.%s (snapshot %s)",
            total,
            batch.topic,
            batch.partition,
            self.namespace,
            self.table_name,
            snapshot.snapshot_id if snapshot else None,
        )


class ExactlyOnceIcebergSink(IcebergBatchingSink):
    """Idempotent variant that skips records whose key already exists in the table.

    This makes at-least-once delivery safe to replay. The lookup is a metadata-
    pruned Iceberg scan per batch, so keep batches reasonably sized.
    """

    def _existing_keys(self, table: Table, keys: list[str]) -> set[str]:
        if not keys:
            return set()
        key_field = self.table_spec.key_field
        predicate = ", ".join(repr(k) for k in sorted(set(keys)))
        try:
            scan = table.scan(
                row_filter=f"{key_field} in ({predicate})",
                selected_fields=(key_field,),
            )
            return {row[key_field] for row in scan.to_arrow().to_pylist()}
        except Exception:
            # A failed dedup lookup must not silently drop data; fall back to
            # appending everything (at-least-once) and log it.
            logger.exception("dedup lookup failed for %s.%s", self.namespace, self.table_name)
            return set()

    def write(self, batch: SinkBatch) -> None:
        table = self.table
        key_field = self.table_spec.key_field
        total = 0

        for chunk in batch.iter_chunks(self.chunk_size):
            rows = self._rows(chunk)
            if not rows:
                continue

            keys = [str(r[key_field]) for r in rows if r.get(key_field) is not None]
            existing = self._existing_keys(table, keys)

            seen: set[str] = set()
            new_rows: list[dict[str, Any]] = []
            for row in rows:
                key = row.get(key_field)
                key = None if key is None else str(key)
                if key is not None and (key in existing or key in seen):
                    continue
                if key is not None:
                    seen.add(key)
                new_rows.append(row)

            if not new_rows:
                logger.info("all %s record(s) already present; skipping chunk", len(rows))
                continue

            arrow = self._to_arrow(new_rows)
            if arrow is None:
                continue
            table.append(arrow)
            total += arrow.num_rows

        if not total:
            return

        snapshot = table.current_snapshot()
        logger.info(
            "committed snapshot %s with %s new record(s)",
            snapshot.snapshot_id if snapshot else None,
            total,
        )

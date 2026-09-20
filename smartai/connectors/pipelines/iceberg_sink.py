"""Iceberg lakehouse writer backed by S3, cataloged through Gravitino's REST API.

Gravitino exposes an Iceberg REST catalog endpoint, so PyIceberg talks to it with
the standard `rest` catalog type — no vendor lock-in. Records are appended as
PyArrow tables. Iceberg gives us schema evolution, hidden partitioning, and
snapshot isolation on top of plain S3 object storage.

This is the plain (non-QuixStreams) writer used for synchronous appends. The
streaming pipeline uses `IcebergBatchingSink` in `lakehouse_sink.py`, which is
re-exported here for convenience.
"""

from __future__ import annotations

import logging
from typing import Optional, Sequence, Union

from pyiceberg.catalog import Catalog
from pyiceberg.exceptions import NamespaceAlreadyExistsError, NoSuchTableError
from pyiceberg.table import Table

from smartai.connectors.pipelines.lakehouse_sink import (  # noqa: F401  (re-export)
    ExactlyOnceIcebergSink,
    IcebergBatchingSink,
    align_table_schema,
)
from smartai.core.settings import Settings
from smartai.server.lakehouse.schema import (
    CAPTURE_SCHEMA,
    CAPTURE_TABLE_SPEC,
    ImageCaptureRecord,
    IcebergTableSpec,
)

logger = logging.getLogger(__name__)

# Kept as module-level names for backwards compatibility.
ICEBERG_SCHEMA = CAPTURE_SCHEMA
PARTITION_SPEC = CAPTURE_TABLE_SPEC.partition_spec

Record = Union[ImageCaptureRecord, dict]


class IcebergSink:
    """Synchronous Iceberg writer for image-capture records."""

    def __init__(
        self,
        settings: Settings,
        table_spec: IcebergTableSpec = CAPTURE_TABLE_SPEC,
        table_name: Optional[str] = None,
    ) -> None:
        self._settings = settings
        self._table_spec = table_spec
        self._table_name = table_name or settings.iceberg.capture_table
        self._catalog: Optional[Catalog] = None
        self._table: Optional[Table] = None

    @property
    def identifier(self) -> tuple[str, str]:
        return (self._settings.iceberg.namespace, self._table_name)

    def start(self) -> None:
        """Connect to the catalog and ensure the namespace/table exist."""
        s = self._settings
        logger.info("connecting to iceberg REST catalog at %s", s.iceberg.rest_catalog_uri)
        self._catalog = s.load_iceberg_catalog()

        try:
            self._catalog.create_namespace(s.iceberg.namespace)
        except NamespaceAlreadyExistsError:
            pass

        try:
            self._table = align_table_schema(
                self._catalog.load_table(self.identifier), self._table_spec.iceberg_schema
            )
        except NoSuchTableError:
            self._table = self._catalog.create_table(
                identifier=self.identifier,
                schema=self._table_spec.iceberg_schema,
                partition_spec=self._table_spec.partition_spec,
            )

    @property
    def table(self) -> Table:
        if self._table is None:
            self.start()
        assert self._table is not None
        return self._table

    def write(self, records: Sequence[Record]) -> Optional[int]:
        """Append records and return the resulting snapshot id."""
        if not records:
            return None
        rows = [
            r.model_dump(mode="json") if isinstance(r, ImageCaptureRecord) else dict(r)
            for r in records
        ]
        # Snapshot-isolated append; safe under concurrent writers via Gravitino.
        table = self.table
        table.append(self._table_spec.to_arrow(rows))
        snapshot = table.current_snapshot()
        return snapshot.snapshot_id if snapshot else None

"""PostgreSQL tables of the connections (HTTP and DHIS2) and their run history.

`connections` is the registry: what a connection is (`type`, `source`), what it
is for (`usage`: pulling data, form lookups or both) and how it is reached. It
is the source of truth; ClickHouse keeps a mirror (`smartai.connectors.tables`)
next to the data and metadata the connections bring in.

The secret (token, password or API key) is stored Fernet-encrypted in
`secret_encrypted` and never leaves the server except into the source process
(or a live lookup). Databases from before the rename have their `http_connections`
/ `http_connection_runs` tables renamed by :func:`rename_legacy_connection_tables`.
"""

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Connection, inspect, text
from sqlmodel import Field, SQLModel

from smartai.server.forms.models import _json_column, _timestamp, utcnow

TYPE_HTTP = "http"
TYPE_DHIS2 = "dhis2"
TYPE_FHIR = "fhir"
TYPE_HL7 = "hl7v2"

#: What a connection is for: scheduled pulls, form lookups, or both.
USAGE_PULL = "pull"
USAGE_FORMS = "forms"
USAGE_BOTH = "both"

STATUS_ACTIVE = "active"
STATUS_STOPPED = "stopped"

RUN_RUNNING = "running"
RUN_SUCCEEDED = "succeeded"
RUN_FAILED = "failed"
RUN_CANCELLED = "cancelled"


class DataConnection(SQLModel, table=True):
    __tablename__ = "connections"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    name: str
    #: `http` (an HTTP connection) or `dhis2` (a DHIS2 connection).
    type: str = Field(default=TYPE_HTTP, index=True)
    description: Optional[str] = None
    #: `pull` (scheduled pulls into ClickHouse), `forms` (form lookups only, never
    #: scheduled) or `both`.
    usage: str = Field(default=USAGE_PULL, index=True)
    #: The server / request URL it reads from, without a query string (derived from the spec).
    source: Optional[str] = None
    #: Also index its metadata in Typesense, for search fields.
    search_index: bool = False
    #: Casdoor organisation that owns it; NULL: managed by the global administrators.
    organization: Optional[str] = Field(default=None, index=True)
    #: The validated `ConnectionSpec` / `Dhis2ConnectionSpec`, without the secret.
    spec: dict[str, Any] = Field(sa_column=_json_column())
    secret_encrypted: Optional[str] = None
    #: HTTP: minutes between runs. DHIS2: the shortest enabled stream interval
    #: (the per-stream intervals are in the spec).
    interval_minutes: int = 60
    #: `active` (scheduled) or `stopped`.
    status: str = Field(default=STATUS_ACTIVE, index=True)
    #: Incremental position after the last successful run.
    watermark: Optional[str] = None
    #: DHIS2: the incremental position of each stream (DHIS2 server-local time).
    watermarks: Optional[dict[str, Any]] = Field(default=None, sa_column=_json_column(nullable=True))
    last_run_at: Optional[datetime] = Field(default=None, sa_column=_timestamp(nullable=True))
    last_status: Optional[str] = None
    last_error: Optional[str] = None
    last_records: Optional[int] = None
    created_by: Optional[str] = None
    updated_by: Optional[str] = None
    created_at: datetime = Field(default_factory=utcnow, sa_column=_timestamp())
    updated_at: datetime = Field(default_factory=utcnow, sa_column=_timestamp())


class DataConnectionRun(SQLModel, table=True):
    __tablename__ = "connection_runs"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    connection_id: uuid.UUID = Field(index=True)
    workflow_id: str
    run_id: Optional[str] = None
    #: `schedule`, `manual` or (DHIS2) `backfill`.
    trigger: str = "schedule"
    #: DHIS2: `data`, `tracker` or `metadata`.
    stream: Optional[str] = None
    status: str = Field(default=RUN_RUNNING, index=True)
    started_at: datetime = Field(default_factory=utcnow, sa_column=_timestamp(index=True))
    finished_at: Optional[datetime] = Field(default=None, sa_column=_timestamp(nullable=True))
    records: int = 0
    pages: int = 0
    watermark: Optional[str] = None
    error: Optional[str] = None



#: Columns added after the tables were first created: `create_all` never alters a table.
_ADDED_COLUMNS = {
    "connections": {
        "type": f"VARCHAR NOT NULL DEFAULT '{TYPE_HTTP}'",
        "watermarks": "{json}",
        "usage": f"VARCHAR NOT NULL DEFAULT '{USAGE_PULL}'",
        "source": "VARCHAR",
        "search_index": "BOOLEAN NOT NULL DEFAULT FALSE",
    },
    "connection_runs": {"stream": "VARCHAR"},
}

#: Table names before the registry was renamed.
_RENAMED_TABLES = {"http_connections": "connections", "http_connection_runs": "connection_runs"}


def rename_legacy_connection_tables(connection: Connection) -> None:
    """Rename `http_connections` / `http_connection_runs` to their current names.

    Runs before `create_all` (which would otherwise create the new, empty tables);
    indexes keep their old names, which is harmless.
    """
    tables = set(inspect(connection).get_table_names())
    for old, new in _RENAMED_TABLES.items():
        if old in tables and new not in tables:
            connection.execute(text(f"ALTER TABLE {old} RENAME TO {new}"))


def upgrade_connection_tables(connection: Connection) -> None:
    """Add the columns an older database lacks. Idempotent; run after `create_all`."""
    inspector = inspect(connection)
    tables = set(inspector.get_table_names())
    for table, columns in _ADDED_COLUMNS.items():
        if table not in tables:
            continue
        existing = {column["name"] for column in inspector.get_columns(table)}
        for name, sql_type in columns.items():
            if name not in existing:
                sql_type = sql_type.format(json="JSONB" if connection.dialect.name == "postgresql" else "JSON")
                connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}"))

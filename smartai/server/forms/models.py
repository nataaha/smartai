"""PostgreSQL tables of the form engine.

Definitions and submissions are stored apart, and an instance is pinned to the
definition version it was filled in against, so publishing v4 never invalidates
what was captured with v3.
"""

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import JSON, Column, DateTime, UniqueConstraint, inspect, text
from sqlalchemy.engine import Connection
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _json_column(nullable: bool = False) -> Column:
    return Column(JSON().with_variant(JSONB, "postgresql"), nullable=nullable)


def _timestamp(nullable: bool = False, index: bool = False) -> Column:
    return Column(DateTime(timezone=True), nullable=nullable, index=index)


class FormDefinition(SQLModel, table=True):
    __tablename__ = "form_definitions"
    __table_args__ = (UniqueConstraint("form_key", "version", name="uq_form_definitions_key_version"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    form_key: str = Field(index=True)
    version: int
    name: str
    status: str = Field(default="draft", index=True)
    form_engine: str
    #: The whole validated `FormDefinitionSpec` document.
    definition: dict[str, Any] = Field(sa_column=_json_column())
    #: Casdoor organisation that owns the form; NULL: shared with every organisation.
    organization: Optional[str] = Field(default=None, index=True)
    created_by: Optional[str] = None
    created_at: datetime = Field(default_factory=utcnow, sa_column=_timestamp())
    updated_at: datetime = Field(default_factory=utcnow, sa_column=_timestamp())
    published_at: Optional[datetime] = Field(default=None, sa_column=_timestamp(nullable=True))


class FormInstance(SQLModel, table=True):
    __tablename__ = "form_instances"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    form_key: str = Field(index=True)
    form_version: int
    #: Workflow state. One workflow per instance, so it lives on the row.
    state: str = Field(index=True)
    data: dict[str, Any] = Field(default_factory=dict, sa_column=_json_column())
    #: `data` as it was before the last write.
    previous_data: Optional[dict[str, Any]] = Field(default=None, sa_column=_json_column(nullable=True))
    assigned_to: Optional[str] = None
    #: The organisation of the person who started it.
    organization: Optional[str] = Field(default=None, index=True)
    #: Sub-form records: the instance (e.g. a patient profile) this one belongs to.
    parent_id: Optional[uuid.UUID] = Field(default=None, index=True)
    parent_form_key: Optional[str] = None
    created_by: str = Field(index=True)
    updated_by: Optional[str] = None
    created_at: datetime = Field(default_factory=utcnow, sa_column=_timestamp())
    updated_at: datetime = Field(default_factory=utcnow, sa_column=_timestamp())


class FormEvent(SQLModel, table=True):
    """Everything that happened to an instance: the audit trail and the Kafka outbox."""

    __tablename__ = "form_events"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    instance_id: uuid.UUID = Field(index=True)
    form_key: str
    form_version: int
    event_type: str
    action: Optional[str] = None
    from_state: Optional[str] = None
    to_state: Optional[str] = None
    actor: str
    comment: Optional[str] = None
    #: Snapshot of the instance data at the time of the event.
    payload: dict[str, Any] = Field(default_factory=dict, sa_column=_json_column())
    occurred_at: datetime = Field(default_factory=utcnow, sa_column=_timestamp(index=True))
    #: When the event reached Kafka; NULL while it still has to be sent.
    published_at: Optional[datetime] = Field(default=None, sa_column=_timestamp(nullable=True, index=True))


class FormFile(SQLModel, table=True):
    __tablename__ = "form_files"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    s3_key: str
    filename: str
    content_type: str
    size: int
    sha256: str = Field(index=True)
    created_by: str
    created_at: datetime = Field(default_factory=utcnow, sa_column=_timestamp())


#: Columns added after the tables were first created: `create_all` never alters a table.
_ADDED_COLUMNS = {
    "form_definitions": {"organization": "VARCHAR"},
    "form_instances": {"organization": "VARCHAR", "parent_id": "UUID", "parent_form_key": "VARCHAR"},
}


def upgrade_form_tables(connection: Connection) -> None:
    """Add the columns an older database lacks. Idempotent; run after `create_all`."""
    inspector = inspect(connection)
    tables = set(inspector.get_table_names())
    for table, columns in _ADDED_COLUMNS.items():
        if table not in tables:
            continue
        existing = {column["name"] for column in inspector.get_columns(table)}
        for name, sql_type in columns.items():
            if name not in existing:
                if sql_type == "UUID" and connection.dialect.name != "postgresql":
                    sql_type = "CHAR(32)"  # how SQLAlchemy's Uuid type is stored elsewhere
                connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}"))
                connection.execute(text(f"CREATE INDEX IF NOT EXISTS ix_{table}_{name} ON {table} ({name})"))

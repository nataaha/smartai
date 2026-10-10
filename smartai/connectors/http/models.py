"""What an HTTP pull connection is, and the inputs/outputs of its Temporal workflow.

A connection is a stored `ConnectionSpec` (request, response, pagination,
incremental filter, optional ClickHouse mapping, retries) plus its credentials.
Every connection runs through the same workflow, source and pipeline; nothing
here is specific to one API.

Pydantic and stdlib only: this module is imported inside the Temporal workflow
sandbox, so it must stay free of I/O and heavy imports.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Literal, Optional
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

AuthType = Literal["none", "bearer", "basic", "api_key"]
PaginationType = Literal["none", "page", "offset", "cursor", "next_link"]
IncrementalMode = Literal["none", "fetch_time", "record_field"]
Trigger = Literal["schedule", "manual"]

IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
RESOURCE = re.compile(r"^[A-Za-z0-9_.-]{1,63}$")
#: Placeholder replaced by the incremental watermark in params, headers and body.
WATERMARK_PLACEHOLDER = "{{watermark}}"

#: ClickHouse column types a mapping may use (each also as `Nullable(...)`).
COLUMN_TYPES: tuple[str, ...] = (
    "String",
    "LowCardinality(String)",
    "Int32",
    "Int64",
    "UInt64",
    "Float64",
    "Bool",
    "Date",
    "DateTime64(3, 'UTC')",
    "UUID",
)
#: Columns every mapped table gets in addition to the mapped ones.
SYSTEM_COLUMNS: tuple[tuple[str, str], ...] = (
    ("_connection_id", "LowCardinality(String)"),
    ("_record_key", "String"),
    ("_fetched_at", "DateTime64(3, 'UTC')"),
)


class SpecModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HttpAuth(SpecModel):
    """How to authenticate. The token/password itself is stored encrypted, apart."""

    type: AuthType = "none"
    #: `basic` only.
    username: Optional[str] = None
    #: `api_key` only: the header (or query parameter) carrying the key.
    key_name: str = "X-API-Key"
    key_location: Literal["header", "query"] = "header"

    @model_validator(mode="after")
    def _username_for_basic(self) -> "HttpAuth":
        if self.type == "basic" and not self.username:
            raise ValueError("basic authentication needs a username")
        return self


class RequestSpec(SpecModel):
    method: Literal["GET", "POST"] = "GET"
    url: str
    params: dict[str, str] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    #: JSON body (POST only).
    body: Optional[Any] = None
    #: Seconds; defaults to `http_connectors.default_timeout`.
    timeout: Optional[float] = Field(default=None, gt=0, le=600)
    verify_tls: bool = True

    @field_validator("url")
    @classmethod
    def _http_url(cls, value: str) -> str:
        value = value.strip()
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("url must be an absolute http:// or https:// URL")
        return value


class ResponseSpec(SpecModel):
    #: Dotted path to the record list in the response body (`data.items`); empty: the body.
    records_path: str = ""
    #: Dotted path of the record's unique id; empty: a hash of the whole record.
    record_key: Optional[str] = None
    #: Dotted path of a field that changes when the record changes (`updated_at`);
    #: empty: the record's content hash. Used to drop unchanged re-reads.
    version_field: Optional[str] = None


class Pagination(SpecModel):
    type: PaginationType = "none"
    #: `page`: page number parameter; `offset`: offset parameter.
    page_param: str = "page"
    offset_param: str = "offset"
    #: Page size parameter (`page`/`offset`); empty: not sent.
    size_param: Optional[str] = "page_size"
    page_size: int = Field(default=100, ge=1, le=100_000)
    start_page: int = Field(default=1, ge=0)
    #: `cursor`: where the next cursor is in the body, and the parameter sending it.
    cursor_path: Optional[str] = None
    cursor_param: str = "cursor"
    #: `next_link`: dotted path of the next page URL in the body; empty: the `Link` header.
    next_link_path: Optional[str] = None
    max_pages: int = Field(default=1000, ge=1)

    @model_validator(mode="after")
    def _cursor_needs_path(self) -> "Pagination":
        if self.type == "cursor" and not self.cursor_path:
            raise ValueError("cursor pagination needs cursor_path")
        return self


class Incremental(SpecModel):
    """Only ask for what changed since the last successful run."""

    #: `fetch_time`: the watermark is when the last run started;
    #: `record_field`: the largest value of `field` seen so far.
    mode: IncrementalMode = "none"
    #: Query parameter the watermark is sent in (it can also be placed anywhere
    #: in params/headers/body with `{{watermark}}`).
    param: Optional[str] = None
    field: Optional[str] = None
    #: How a timestamp watermark is written: iso, date, epoch, epoch_ms, raw or a strftime pattern.
    format: str = "iso"
    #: Re-read this many seconds behind a timestamp watermark.
    overlap_seconds: int = Field(default=0, ge=0)
    #: Used when nothing was synced yet; empty: no filter on the first run.
    initial_value: Optional[str] = None

    @model_validator(mode="after")
    def _field_for_record_mode(self) -> "Incremental":
        if self.mode == "record_field" and not self.field:
            raise ValueError("record_field mode needs field")
        return self


def _nullable_inner(type_: str) -> tuple[bool, str]:
    if type_.startswith("Nullable(") and type_.endswith(")"):
        return True, type_[len("Nullable(") : -1]
    return False, type_


class ColumnMapping(SpecModel):
    name: str
    type: str = "Nullable(String)"
    #: Dotted path in the record; empty: the column name.
    path: Optional[str] = None

    @field_validator("name")
    @classmethod
    def _identifier(cls, value: str) -> str:
        if not IDENTIFIER.match(value) or value.startswith("_"):
            raise ValueError(f"invalid column name {value!r}")
        return value

    @field_validator("type")
    @classmethod
    def _known_type(cls, value: str) -> str:
        _, inner = _nullable_inner(value.strip())
        if inner not in COLUMN_TYPES:
            raise ValueError(f"unsupported column type {value!r}")
        return value.strip()


class TableMapping(SpecModel):
    """A typed ClickHouse view over the connection's rows in the shared tables.

    Each column reads a path of the record's JSON payload, cast to its type.
    """

    table: str
    columns: list[ColumnMapping] = Field(min_length=1)
    #: Kept for older specs; a view has no sorting key of its own.
    order_by: list[str] = Field(default_factory=list)

    @field_validator("table")
    @classmethod
    def _identifier(cls, value: str) -> str:
        if not IDENTIFIER.match(value):
            raise ValueError(f"invalid table name {value!r}")
        return value

    @model_validator(mode="after")
    def _consistent(self) -> "TableMapping":
        names = [c.name for c in self.columns]
        if len(set(names)) != len(names):
            raise ValueError("duplicate column names")
        types = {c.name: c.type for c in self.columns} | dict(SYSTEM_COLUMNS)
        for name in self.order_by:
            if name not in types:
                raise ValueError(f"order_by column {name!r} is not mapped")
            if _nullable_inner(types[name])[0]:
                raise ValueError(f"order_by column {name!r} must not be Nullable")
        return self

    def all_columns(self) -> list[tuple[str, str]]:
        return [*SYSTEM_COLUMNS, *((c.name, c.type) for c in self.columns)]


class PromotedFields(SpecModel):
    """Dotted paths in the record of the values promoted to typed columns of the
    shared tables (the whole record is kept in `payload` either way)."""

    #: Metadata: the label shown in lookups, a code, the parent's id.
    name: Optional[str] = None
    code: Optional[str] = None
    parent: Optional[str] = None
    #: Data: what was measured, where, for which period, the value, and when.
    item: Optional[str] = None
    location: Optional[str] = None
    period: Optional[str] = None
    value: Optional[str] = None
    occurred_at: Optional[str] = None


class TargetSpec(SpecModel):
    """Which shared table the records land in.

    `data` (`connection_data`): facts, keyed by `response.record_key`.
    `metadata` (`connection_metadata`): a reference list — facilities, products,
    codes — that form fields can look values up in (and that can be indexed in
    Typesense).
    """

    table: Literal["data", "metadata"] = "data"
    #: Data: the `data_type` of the rows; metadata: the `resource`. Lookups name it.
    resource: str = "records"
    fields: PromotedFields = Field(default_factory=PromotedFields)

    @field_validator("resource")
    @classmethod
    def _identifier(cls, value: str) -> str:
        value = value.strip()
        if not RESOURCE.match(value):
            raise ValueError("resource may only hold letters, digits, '_', '-' and '.' (at most 63)")
        return value


class LookupSpec(SpecModel):
    """How form fields query the API live: a search request answered with a list.

    The connection's auth, TLS and retry settings apply. `{{q}}` in `params`
    (or the `search_param`) carries what the user typed; `{{id}}` / `id_param`
    looks one value up, to check a submitted value is still valid.
    """

    #: Default: `request.url`.
    url: Optional[str] = None
    params: dict[str, str] = Field(default_factory=dict)
    #: Parameter carrying the search text; empty: only `{{q}}` placeholders.
    search_param: Optional[str] = "q"
    #: Parameter asking for one id; empty: search for the id and match it.
    id_param: Optional[str] = None
    #: Parameter carrying the number of results wanted.
    limit_param: Optional[str] = "limit"
    #: Dotted path to the list in the answer; default: `response.records_path`.
    records_path: Optional[str] = None
    value_field: str = "id"
    label_field: str = "name"

    @field_validator("url")
    @classmethod
    def _http_url(cls, value: Optional[str]) -> Optional[str]:
        if not value:
            return None
        value = value.strip()
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("url must be an absolute http:// or https:// URL")
        return value


class RetrySpec(SpecModel):
    #: Attempts per HTTP request (429, 5xx and network errors are retried).
    attempts: int = Field(default=3, ge=1, le=10)
    wait_min: float = Field(default=1.0, ge=0)
    wait_max: float = Field(default=30.0, ge=0)
    #: Attempts of the whole fetch (Temporal activity) before the run fails.
    max_run_attempts: int = Field(default=3, ge=1, le=20)


class ConnectionSpec(SpecModel):
    """Everything about a connection except identity, schedule and secret."""

    request: RequestSpec
    auth: HttpAuth = Field(default_factory=HttpAuth)
    response: ResponseSpec = Field(default_factory=ResponseSpec)
    pagination: Pagination = Field(default_factory=Pagination)
    incremental: Incremental = Field(default_factory=Incremental)
    target: TargetSpec = Field(default_factory=TargetSpec)
    #: A typed view over the connection's rows, named `mapping.table`.
    mapping: Optional[TableMapping] = None
    #: Live queries from form fields; empty: forms use the stored rows only.
    lookup: Optional[LookupSpec] = None
    retry: RetrySpec = Field(default_factory=RetrySpec)


class ConnectionRuntime(BaseModel):
    """A connection as the source process needs it — secret included.

    Handed to the source process directly (pickled), never through Temporal.
    """

    id: str
    organization: Optional[str] = None
    spec: ConnectionSpec
    secret: Optional[str] = None
    #: Also index metadata records in Typesense.
    search_index: bool = False


# ── workflow I/O ──────────────────────────────────────────────────────────────


class HttpPullRequest(BaseModel):
    connection_id: str
    trigger: Trigger = "schedule"


class HttpPullState(BaseModel):
    found: bool = True
    active: bool = True
    watermark: Optional[str] = None
    #: The `http_connection_runs` row recording this run.
    run_record_id: Optional[str] = None
    max_run_attempts: int = 3


class HttpSourceJob(BaseModel):
    connection_id: str
    #: Temporal run id; tags every record of the run.
    run_id: str
    watermark: Optional[str] = None


class HttpSourceResult(BaseModel):
    #: Next watermark (unchanged when nothing new was seen).
    watermark: Optional[str] = None
    records: int = 0
    pages: int = 0


class HttpPullUpdate(BaseModel):
    connection_id: str
    run_record_id: Optional[str] = None
    status: Literal["succeeded", "failed", "cancelled"]
    watermark: Optional[str] = None
    records: int = 0
    pages: int = 0
    error: Optional[str] = None


class HttpPullResult(BaseModel):
    connection_id: str
    status: Literal["succeeded", "skipped"]
    watermark: Optional[str] = None
    records: int = 0
    pages: int = 0


# ── helpers (pure) ────────────────────────────────────────────────────────────


def resolve_path(value: Any, path: Optional[str]) -> Any:
    """`a.b.0.c` into nested dicts/lists; empty path is the value itself, a miss is None."""
    if not path:
        return value
    current = value
    for part in path.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.lstrip("-").isdigit():
            index = int(part)
            current = current[index] if -len(current) <= index < len(current) else None
        else:
            return None
        if current is None:
            return None
    return current


def parse_timestamp(value: Any) -> Optional[datetime]:
    """A datetime from an ISO string or epoch seconds/milliseconds; None if it is neither."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, bool):
        return None
    elif isinstance(value, (int, float)):
        seconds = value / 1000 if value > 1e11 else value
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    elif isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def format_watermark(value: str, fmt: str) -> str:
    """The watermark as the API expects it; values that are not timestamps pass through."""
    if fmt == "raw":
        return value
    parsed = parse_timestamp(value)
    if parsed is None:
        return value
    if fmt == "iso":
        return parsed.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    if fmt == "date":
        return parsed.date().isoformat()
    if fmt == "epoch":
        return str(int(parsed.timestamp()))
    if fmt == "epoch_ms":
        return str(int(parsed.timestamp() * 1000))
    return parsed.strftime(fmt)


def watermark_order(value: Any) -> tuple[int, Any]:
    """Sort key making numbers, timestamps and strings comparable among themselves."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return (0, float(value))
    if isinstance(value, str):
        try:
            return (0, float(value))
        except ValueError:
            pass
        parsed = parse_timestamp(value)
        if parsed is not None:
            return (1, parsed.timestamp())
    return (2, str(value))

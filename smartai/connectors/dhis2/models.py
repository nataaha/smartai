"""What a DHIS2 connection is, and the inputs/outputs of its Temporal workflows.

A DHIS2 connection is a stored `Dhis2ConnectionSpec` (server, scope, one schedule
per stream, tuning) plus its password. It is kept in the same table as the HTTP
pull connections and managed through the same `/connections` API; the records it
fetches go through the DHIS2 pipeline (`dhis2.raw.*` topics -> ClickHouse).

Pydantic and stdlib only: this module is imported inside the Temporal workflow
sandbox, so it must stay free of I/O and heavy imports.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Literal, Optional
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

Stream = Literal["data", "tracker", "metadata"]
STREAMS: tuple[str, ...] = ("data", "tracker", "metadata")
Trigger = Literal["schedule", "manual", "backfill"]

MODE_INCREMENTAL = "incremental"
MODE_BACKFILL = "backfill"

#: The id written into every row and Kafka key (`source_id`).
SOURCE_ID = re.compile(r"^[A-Za-z0-9_-]{1,63}$")

DEFAULT_METADATA_RESOURCES: tuple[str, ...] = (
    "dataElements",
    "categoryOptionCombos",
    "organisationUnits",
    "dataSets",
    "programs",
    "programStages",
    "trackedEntityAttributes",
)


class SpecModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Dhis2Streams(SpecModel):
    """Minutes between scheduled runs of each stream; 0 turns that stream's schedule off."""

    data: int = Field(default=15, ge=0, le=60 * 24 * 31)
    tracker: int = Field(default=15, ge=0, le=60 * 24 * 31)
    metadata: int = Field(default=360, ge=0, le=60 * 24 * 31)

    def intervals(self) -> dict[str, int]:
        return {stream: getattr(self, stream) for stream in STREAMS}

    def enabled(self) -> dict[str, int]:
        return {stream: minutes for stream, minutes in self.intervals().items() if minutes > 0}


class Dhis2Retry(SpecModel):
    #: Attempts of the whole fetch (Temporal activity) before the run fails.
    max_run_attempts: int = Field(default=5, ge=1, le=20)


class Dhis2ConnectionSpec(SpecModel):
    """Everything about a DHIS2 connection except identity, schedule state and password."""

    #: Server root, without `/api`.
    url: str
    username: str = Field(min_length=1)
    #: Written into every row (`source_id`); unique among DHIS2 connections.
    source_id: str
    #: Empty: whatever the DHIS2 user can see (org units: the user's assigned roots).
    data_sets: list[str] = Field(default_factory=list)
    programs: list[str] = Field(default_factory=list)
    org_units: list[str] = Field(default_factory=list)
    metadata_resources: list[str] = Field(default_factory=lambda: list(DEFAULT_METADATA_RESOURCES))
    streams: Dhis2Streams = Field(default_factory=Dhis2Streams)
    #: How far back the very first incremental run looks; older history is a backfill.
    initial_lookback_days: int = Field(default=30, ge=0)
    #: Re-read this far behind the watermark on every incremental run.
    overlap_seconds: int = Field(default=300, ge=0)
    page_size: int = Field(default=1000, ge=1, le=100_000)
    timeout: float = Field(default=120.0, gt=0, le=3600)
    max_connections: int = Field(default=5, ge=1, le=50)
    #: DHIS2 < 2.41 tracker API: `orgUnit`/`ouMode` instead of `orgUnits`/`orgUnitMode`.
    tracker_legacy_params: bool = False
    retry: Dhis2Retry = Field(default_factory=Dhis2Retry)

    @field_validator("url")
    @classmethod
    def _http_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if value.endswith("/api"):
            value = value[: -len("/api")]
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("url must be an absolute http:// or https:// URL")
        return value

    @field_validator("source_id")
    @classmethod
    def _source_id(cls, value: str) -> str:
        if not SOURCE_ID.match(value):
            raise ValueError("source_id may only hold letters, digits, '_' and '-' (at most 63)")
        return value

    @field_validator("data_sets", "programs", "org_units", "metadata_resources")
    @classmethod
    def _ids(cls, value: list[str]) -> list[str]:
        return [item.strip() for item in value if item and item.strip()]

    def source_settings(self, password: Optional[str]) -> dict[str, Any]:
        """The `DHIS2SourceSettings` fields the source process is built from."""
        return {
            "id": self.source_id,
            "url": self.url,
            "username": self.username,
            "password": password,
            "data_sets": self.data_sets,
            "programs": self.programs,
            "org_units": self.org_units,
            "metadata_resources": self.metadata_resources,
            "initial_lookback_days": self.initial_lookback_days,
            "page_size": self.page_size,
            "timeout": self.timeout,
            "max_connections": self.max_connections,
            "tracker_legacy_params": self.tracker_legacy_params,
        }


# ── workflow I/O ──────────────────────────────────────────────────────────────


class Dhis2PullRequest(BaseModel):
    """An incremental sync of one stream of a connection."""

    connection_id: str
    stream: Stream = "data"
    trigger: Trigger = "schedule"


class Dhis2BackfillRequest(BaseModel):
    """Reload of an inclusive `YYYY-MM-DD` period range (metadata: a full read)."""

    connection_id: str
    stream: Stream = "data"
    start: Optional[str] = None
    end: Optional[str] = None


class Dhis2PullState(BaseModel):
    found: bool = True
    active: bool = True
    #: The stream's watermark (DHIS2 server-local time).
    watermark: Optional[str] = None
    overlap_seconds: int = 300
    #: The `http_connection_runs` row recording this run.
    run_record_id: Optional[str] = None
    max_run_attempts: int = 5


class Dhis2SourceJob(BaseModel):
    """One finite fetch-and-publish run handed to the DHIS2 source."""

    connection_id: str
    stream: Stream
    mode: Literal["incremental", "backfill"]
    #: Temporal run id; tags every record of the run.
    run_id: str
    since: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None


class Dhis2SourceResult(BaseModel):
    """What the source reports once everything it fetched is on Kafka."""

    #: DHIS2 server time taken just before fetching — the next watermark.
    server_time: str
    since: Optional[str] = None
    counts: dict[str, int] = Field(default_factory=dict)


class Dhis2PullUpdate(BaseModel):
    connection_id: str
    stream: Stream
    run_record_id: Optional[str] = None
    status: Literal["succeeded", "failed", "cancelled"]
    #: Set only by a successful incremental run: advances the stream's watermark.
    watermark: Optional[str] = None
    records: int = 0
    error: Optional[str] = None


class Dhis2PullResult(BaseModel):
    connection_id: str
    stream: Stream
    status: Literal["succeeded", "skipped"]
    mode: Literal["incremental", "backfill"] = MODE_INCREMENTAL
    since: Optional[str] = None
    watermark: Optional[str] = None
    counts: dict[str, int] = Field(default_factory=dict)


# ── helpers (pure) ────────────────────────────────────────────────────────────


def calculate_since(watermark: Optional[str], overlap_seconds: int) -> Optional[str]:
    """Start of the next incremental window: the watermark minus the overlap.

    `None` (nothing synced yet) is passed through; the source then applies its
    initial lookback.
    """
    if not watermark:
        return None
    start = datetime.fromisoformat(watermark) - timedelta(seconds=max(0, overlap_seconds))
    return start.isoformat(timespec="milliseconds")


def month_chunks(start: str, end: str) -> list[tuple[str, str]]:
    """Split an inclusive `YYYY-MM-DD` range into calendar-month chunks."""
    first, last = date.fromisoformat(start[:10]), date.fromisoformat(end[:10])
    if last < first:
        raise ValueError(f"backfill end {end} is before start {start}")
    chunks: list[tuple[str, str]] = []
    cursor = first
    while cursor <= last:
        next_month = (cursor.replace(day=1) + timedelta(days=32)).replace(day=1)
        chunk_end = min(next_month - timedelta(days=1), last)
        chunks.append((cursor.isoformat(), chunk_end.isoformat()))
        cursor = chunk_end + timedelta(days=1)
    return chunks


def merge_counts(total: dict[str, int], counts: dict[str, int]) -> dict[str, int]:
    for key, value in counts.items():
        total[key] = total.get(key, 0) + value
    return total

"""Request and response bodies of the `/connections` API.

A connection is an "HTTP connection" (`type: http`, spec `ConnectionSpec`), a
"DHIS2 connection" (`type: dhis2`, spec `Dhis2ConnectionSpec`) or a "FHIR
connection" (`type: fhir`, spec `FhirConnectionSpec`) or an "HL7 v2 connection"
(`type: hl7v2`, spec `Hl7ConnectionSpec`) — a sender pushing to the MLLP listener. Secrets are
write-only: they are accepted on create/update/test and never returned — a
connection only reports `has_secret`.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

from smartai.connectors.dhis2.models import Dhis2ConnectionSpec, Stream
from smartai.connectors.fhir.models import FhirConnectionSpec
from smartai.connectors.hl7.models import Hl7ConnectionSpec
from smartai.connectors.http.models import ConnectionSpec

ConnectionType = Literal["http", "dhis2", "fhir", "hl7v2"]
#: `pull`: scheduled pulls into ClickHouse; `forms`: form lookups only (never
#: scheduled); `both`.
ConnectionUsage = Literal["pull", "forms", "both"]
AnySpec = Union[ConnectionSpec, Dhis2ConnectionSpec, FhirConnectionSpec, Hl7ConnectionSpec]
_SPECS: dict[str, type[BaseModel]] = {
    "http": ConnectionSpec,
    "dhis2": Dhis2ConnectionSpec,
    "fhir": FhirConnectionSpec,
    "hl7v2": Hl7ConnectionSpec,
}


def _spec_for_type(data: Any, default_type: Optional[str]) -> Any:
    """Validate `spec` as the model of `type`, so a union never guesses."""
    if isinstance(data, dict) and isinstance(data.get("spec"), dict):
        kind = data.get("type") or default_type
        if kind in _SPECS:
            data = {**data, "spec": _SPECS[kind].model_validate(data["spec"])}
    return data


class ConnectionCapabilities(BaseModel):
    view: bool = False
    create: bool = False
    update: bool = False
    delete: bool = False
    run: bool = False
    #: Sees and manages the connections of every organisation.
    manage_all_organizations: bool = False


class Hl7Endpoint(BaseModel):
    """What a device or system needs to send HL7 v2 messages to the MLLP listener."""

    #: `hl7.public_address` as configured (`mllp://hl7.example.org:2575`).
    address: Optional[str] = None
    #: The host name senders connect to, when `hl7.public_address` names one.
    domain: Optional[str] = None
    #: The IP addresses senders connect to: the address given, or what the domain resolves to.
    ip_addresses: list[str] = Field(default_factory=list)
    #: The port senders connect to (the public one, else `hl7.port`).
    port: int
    #: Whether the listener (or the proxy in front of it) speaks TLS.
    tls: bool = False
    transport: str = "TCP"
    framing: str = "MLLP (0x0B … 0x1C 0x0D)"
    acknowledgement: str = "Original mode (MSH-15/16 not used): AA accepted, AE resend, AR rejected"
    #: Character set assumed when a message declares none.
    charset: str = "utf-8"
    max_message_bytes: int
    idle_timeout_seconds: float


class ConnectionsMe(BaseModel):
    organization: Optional[str] = None
    capabilities: ConnectionCapabilities
    #: Where HL7 v2 senders connect (`hl7.public_address`), when configured.
    hl7_listener: Optional[str] = None
    #: The listener's connection details, for setting up a sender.
    hl7_endpoint: Optional[Hl7Endpoint] = None


class ConnectionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: ConnectionType = "http"
    name: str = Field(min_length=1, max_length=200)
    description: Optional[str] = None
    spec: AnySpec
    #: HTTP: bearer token, password or API key, depending on `spec.auth.type`.
    #: DHIS2: the password of `spec.username`. FHIR: the password, bearer token or
    #: client secret, depending on `spec.auth.type`.
    secret: Optional[str] = None
    #: HTTP and FHIR; a DHIS2 connection has an interval per stream in `spec.streams`.
    interval_minutes: int = Field(default=60, ge=1, le=60 * 24 * 31)
    usage: ConnectionUsage = "pull"
    #: Also index the metadata it pulls in Typesense, for search fields.
    search_index: bool = False
    #: Start the schedule right away.
    active: bool = True

    @model_validator(mode="before")
    @classmethod
    def _typed_spec(cls, data: Any) -> Any:
        return _spec_for_type(data, "http")

    @model_validator(mode="after")
    def _spec_matches_type(self) -> "ConnectionCreate":
        if not isinstance(self.spec, _SPECS[self.type]):
            raise ValueError(f"spec is not a {self.type} connection spec")
        return self


class ConnectionUpdate(BaseModel):
    """Only the fields given change. An omitted `secret` keeps the stored one."""

    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = None
    #: Of the connection's type (which never changes); checked by the service.
    spec: Optional[AnySpec] = None
    secret: Optional[str] = None
    clear_secret: bool = False
    interval_minutes: Optional[int] = Field(default=None, ge=1, le=60 * 24 * 31)
    usage: Optional[ConnectionUsage] = None
    search_index: Optional[bool] = None
    #: Forget the incremental position (DHIS2: of every stream), so the next run
    #: reads from the start again.
    reset_watermark: bool = False


class ConnectionOut(BaseModel):
    id: str
    type: ConnectionType = "http"
    name: str
    description: Optional[str] = None
    organization: Optional[str] = None
    usage: ConnectionUsage = "pull"
    #: The URL it reads from (no query string).
    source: Optional[str] = None
    #: The tag in its ClickHouse rows (DHIS2: `source_id`; HTTP: the id).
    source_id: str = ""
    search_index: bool = False
    #: pull, forms, data, metadata, live_query, search_index.
    capabilities: list[str] = Field(default_factory=list)
    #: What form fields can look up in it.
    resources: list[str] = Field(default_factory=list)
    spec: AnySpec
    has_secret: bool
    interval_minutes: int
    status: str
    watermark: Optional[str] = None
    #: DHIS2: the watermark of each stream.
    watermarks: dict[str, str] = Field(default_factory=dict)
    last_run_at: Optional[datetime] = None
    last_status: Optional[str] = None
    last_error: Optional[str] = None
    last_records: Optional[int] = None
    created_by: Optional[str] = None
    updated_by: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    #: Set when the change was saved but Temporal could not be updated; the
    #: worker brings the schedule in line when it next starts.
    schedule_warning: Optional[str] = None
    #: Set when the change was saved but ClickHouse (the mirror, the mapped view)
    #: could not be updated; the worker catches up when it next starts.
    warehouse_warning: Optional[str] = None


class RunOut(BaseModel):
    id: str
    workflow_id: str
    trigger: str
    #: DHIS2: the stream the run synced.
    stream: Optional[str] = None
    status: str
    started_at: datetime
    finished_at: Optional[datetime] = None
    records: int = 0
    pages: int = 0
    watermark: Optional[str] = None
    error: Optional[str] = None


class RunStarted(BaseModel):
    workflow_id: str


class BackfillRange(BaseModel):
    """DHIS2: reload an inclusive period range of one stream; metadata has no periods and needs none."""

    model_config = ConfigDict(extra="forbid")

    stream: Stream = "data"
    start: Optional[date] = Field(None, description="First period day (YYYY-MM-DD)")
    end: Optional[date] = Field(None, description="Last period day (YYYY-MM-DD)")

    @model_validator(mode="after")
    def _range_is_complete(self) -> "BackfillRange":
        if self.stream == "metadata":
            return self
        if self.start is None or self.end is None:
            raise ValueError("start and end are required")
        if self.end < self.start:
            raise ValueError("end must not be before start")
        return self


class ConnectionTest(BaseModel):
    """Try a request before (or without) saving it.

    For a saved connection, anything omitted comes from it — the stored secret too.
    """

    model_config = ConfigDict(extra="forbid")

    #: For an unsaved connection; default `http`. A saved one keeps its own.
    type: Optional[ConnectionType] = None
    spec: Optional[AnySpec] = None
    secret: Optional[str] = None
    #: Send this watermark instead of the stored one / the initial value (HTTP).
    watermark: Optional[str] = None
    #: HL7 v2: a message to check against the connection and parse — nothing is stored.
    sample_message: Optional[str] = Field(default=None, max_length=1_000_000)

    @model_validator(mode="before")
    @classmethod
    def _typed_spec(cls, data: Any) -> Any:
        return _spec_for_type(data, None)


class ReindexResult(BaseModel):
    documents: int


class MappedPreview(BaseModel):
    row: Optional[dict[str, Any]] = None
    error: Optional[str] = None


class ConnectionTestResult(BaseModel):
    ok: bool
    status_code: Optional[int] = None
    #: The request URL, without its query string (it may carry an API key).
    url: Optional[str] = None
    watermark_sent: Optional[str] = None
    records: int = 0
    sample: list[dict[str, Any]] = Field(default_factory=list)
    #: `spec.mapping` applied to the sample.
    mapped: list[MappedPreview] = Field(default_factory=list)
    error: Optional[str] = None

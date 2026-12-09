from __future__ import annotations

import logging
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Optional
from urllib.parse import urlsplit

import boto3
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator
from pyiceberg.catalog.rest import RestCatalog
from sqlalchemy.engine import URL
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)

logger = logging.getLogger(__name__)

#: The YAML config file (YAML despite the extension); see `smartai.utils.config`.
DEFAULT_CONFIG_PATH = "/opt/smartai/config.ini"
#: YAML file the `Settings` being built reads; set only by `Settings.from_yaml`, so a
#: bare `Settings()` (tests) is defaults + environment and needs no file.
_yaml_path: ContextVar[Optional[str]] = ContextVar("smartai_settings_yaml_path", default=None)


class AWSSettings(BaseModel):
    """`aws:` section of the YAML config.

    The YAML uses the short key names (`bucket_name`, `region`, ...) while the code
    historically referred to the `s3_`-prefixed names, so both are accepted.
    """

    model_config = ConfigDict(populate_by_name=True)

    access_key_id: str = ""
    secret_access_key: str = ""
    region: str = Field(default="us-west-2", validation_alias=AliasChoices("region", "s3_region"))
    s3_bucket_name: str = Field(
        default="", validation_alias=AliasChoices("bucket_name", "s3_bucket_name")
    )
    s3_warehouse: str = Field(
        default="", validation_alias=AliasChoices("warehouse", "s3_warehouse")
    )
    s3_image_prefix: str = Field(
        default="images", validation_alias=AliasChoices("image_prefix", "s3_image_prefix")
    )
    # Real AWS S3 needs virtual-hosted-style addressing; only MinIO-likes need path style.
    s3_path_style_access: bool = Field(
        default=False, validation_alias=AliasChoices("path_style_access", "s3_path_style_access")
    )
    # None means "use the default AWS endpoint" — boto3 rejects an empty string.
    s3_endpoint: Optional[str] = Field(
        default=None, validation_alias=AliasChoices("endpoint", "endpoint_url", "s3_endpoint")
    )

    @property
    def endpoint_url(self) -> Optional[str]:
        return self.s3_endpoint or None

    def boto3_kwargs(self) -> dict[str, Any]:
        """Keyword arguments for `boto3.client("s3", ...)`."""
        kwargs: dict[str, Any] = {
            "region_name": self.region,
            "aws_access_key_id": self.access_key_id or None,
            "aws_secret_access_key": self.secret_access_key or None,
        }
        if self.endpoint_url:
            kwargs["endpoint_url"] = self.endpoint_url
        if self.s3_path_style_access:
            from botocore.config import Config as BotoConfig

            kwargs["config"] = BotoConfig(s3={"addressing_style": "path"})
        return kwargs


class IcebergSettings(BaseModel):
    """`iceberg:` section of the YAML config.

    `catalog_uri` is the Gravitino server base URL (used for the metalake/catalog
    bootstrap REST calls). `rest_uri` is Gravitino's *Iceberg REST catalog* endpoint,
    which is what PyIceberg talks to; when unset it is derived from `catalog_uri`.
    """

    model_config = ConfigDict(populate_by_name=True)

    catalog_uri: str = "http://localhost:8090"
    #: Create the metalake/catalog through the Gravitino server API at startup.
    #: Set false when only the standalone Iceberg REST server is deployed: it has
    #: no admin API and serves the single catalog defined in its own config.
    bootstrap_catalog: bool = True
    rest_uri: Optional[str] = None
    #: Gravitino's Iceberg REST service listens on this port by default; only used
    #: to derive `rest_uri` when it isn't set explicitly.
    rest_port: int = 9001
    #: Path prefix the Iceberg REST service expects. Gravitino only requires one
    #: when its REST server is configured with the multi-catalog `gravitino`
    #: backend; a single-catalog deployment 404s on any prefix, so default to none.
    rest_prefix: Optional[str] = None
    #: Value sent as the `warehouse` config parameter to the REST catalog. Gravitino
    #: treats it as a catalog name, so leave it unset unless your catalog needs it.
    rest_warehouse: Optional[str] = None
    #: PyIceberg REST auth manager: "noop" (unauthenticated), "oauth2", "basic", ...
    auth_type: str = "noop"
    auth_token: Optional[str] = None
    #: Iceberg credential delegation ("vended-credentials" / "remote-signing").
    #: We hold our own S3 credentials, and asking Gravitino to vend them fails
    #: unless its REST server is configured with a credential provider — so the
    #: default is to not request delegation at all.
    access_delegation: Optional[str] = None
    #: Base S3 location for table data.
    warehouse: str = "s3://smartai-lakehouse/warehouse"
    namespace: str = "bronze"
    table: str = "observations"
    # Table the streaming (image capture) pipeline sinks into.
    capture_table: str = "image_captures"
    metalake: Optional[str] = "default"
    catalog: Optional[str] = "default"

    @property
    def rest_catalog_uri(self) -> str:
        """The endpoint PyIceberg talks to (NOT the Gravitino admin API)."""
        if self.rest_uri:
            return self.rest_uri.rstrip("/")
        parsed = urlsplit(self.catalog_uri)
        host = parsed.hostname or "localhost"
        scheme = parsed.scheme or "http"
        return f"{scheme}://{host}:{self.rest_port}/iceberg"

    @property
    def table_identifier(self) -> tuple[str, str]:
        return (self.namespace, self.table)

    @property
    def capture_table_identifier(self) -> tuple[str, str]:
        return (self.namespace, self.capture_table)


class BrokerSettings(BaseModel):
    """`broker:` section of the YAML config (Kafka)."""

    model_config = ConfigDict(populate_by_name=True)

    servers: str = Field(
        default="localhost:9092",
        validation_alias=AliasChoices("servers", "broker_address", "bootstrap_servers"),
    )
    username: Optional[str] = None
    password: Optional[str] = None

    topic_raw: str = "observations.raw"
    consumer_group: str = "smartai-lakehouse-sink"
    auto_offset_reset: str = "earliest"

    # IcebergBatchingSink flush controls.
    batch_size: int = 500
    flush_interval: float = 10.0


class ClickHouseSettings(BaseModel):
    """`clickhouse:` section of the YAML config (the legacy key `dw:` also works).

    ClickHouse is the serving layer over the Iceberg lakehouse: the Bronze capture
    table on S3 is materialised into `database.capture_table` and queried from
    there (see `smartai.connectors.sinks.clickhouse.IcebergClickHouseSync`).
    """

    model_config = ConfigDict(populate_by_name=True)

    host: str = "localhost"
    port: int = 8123
    username: str = Field(default="default", validation_alias=AliasChoices("username", "user"))
    password: str = ""
    secure: bool = False
    database: str = "lakehouse"

    #: Table the Iceberg capture table is materialised into and served from.
    capture_table: str = "image_captures"
    #: Table the generic Kafka -> ClickHouse sink writes raw JSON payloads to.
    stream_table: str = "kafka_stream"

    #: How ClickHouse reads Iceberg:
    #:  * "table_function" — `icebergS3(<table location>, ...)`, no catalog needed.
    #:  * "rest_catalog"   — a `DataLakeCatalog` database over Gravitino's Iceberg
    #:                       REST endpoint (needs `allow_database_iceberg`).
    source_mode: Literal["table_function", "rest_catalog"] = "table_function"
    #: When set, `icebergS3Cluster(<cluster>, ...)` spreads the scan over a cluster.
    cluster: Optional[str] = None
    #: Name of the DataLakeCatalog database created in "rest_catalog" mode.
    catalog_database: str = "iceberg_catalog"

    #: Minimum seconds between two automatic Iceberg -> ClickHouse syncs; a request
    #: arriving sooner is served from what is already materialised.
    sync_min_interval: float = 5.0
    #: Re-read this far behind the current watermark so records the Kafka sink
    #: committed slightly out of order are not missed. Duplicates collapse in the
    #: ReplacingMergeTree.
    sync_lookback_seconds: float = 60.0
    #: Hard cap on the page size a single query may ask for.
    max_page_size: int = 1000
    #: Lifetime of the presigned image URLs handed back with query results.
    image_url_ttl_seconds: int = 3600


class TemporalSettings(BaseModel):
    """`temporal:` section of the YAML config (workflow orchestration)."""

    address: str = "localhost:7233"
    namespace: str = "default"
    #: Task queue the ingestion worker polls and the schedules start workflows on.
    task_queue: str = "smartai-dhis2"
    tls: bool = False
    #: Temporal Cloud API key; implies TLS.
    api_key: Optional[str] = None


class DHIS2SourceSettings(BaseModel):
    """One DHIS2 instance (an entry of `dhis2.sources`).

    DHIS2 connections are managed in the web app now; a config entry seeds one
    when the worker starts (`dhis2.seed_connections`). The source process is also
    handed one of these, built from the stored connection.
    """

    model_config = ConfigDict(populate_by_name=True)

    id: str = "default"
    url: str = "http://localhost"
    username: Optional[str] = None
    password: Optional[str] = None
    #: Also index the metadata in Typesense (set from the connection's `search_index`).
    search_index: bool = False

    #: Data sets / programs / org-unit roots to pull. Empty means "whatever the
    #: DHIS2 user can see" (data sets and programs are listed, org units come
    #: from the user's assigned roots).
    data_sets: list[str] = Field(default_factory=list)
    programs: list[str] = Field(default_factory=list)
    org_units: list[str] = Field(default_factory=list)
    #: Metadata resources synced for joining names onto the facts.
    metadata_resources: list[str] = Field(
        default_factory=lambda: [
            "dataElements",
            "categoryOptionCombos",
            "organisationUnits",
            "dataSets",
            "programs",
            "programStages",
            "trackedEntityAttributes",
        ]
    )

    #: Minutes between scheduled runs of each stream; 0 disables that schedule
    #: (copied into the seeded connection).
    data_interval: int = 15
    tracker_interval: int = 15
    metadata_interval: int = 360

    #: How far back the very first incremental run looks (by lastUpdated). Older
    #: history is loaded with the backfill workflow, which pages by period.
    initial_lookback_days: int = 30
    page_size: int = 1000
    timeout: float = 120.0
    max_connections: int = 5
    #: DHIS2 < 2.41 tracker API: `orgUnit`/`ouMode` instead of `orgUnits`/`orgUnitMode`.
    tracker_legacy_params: bool = False

    @property
    def api_url(self) -> str:
        return self.url.rstrip("/") + "/api"


class DHIS2Settings(BaseModel):
    """`dhis2:` section of the YAML config.

    The flat legacy layout (`url`/`username`/`password` at the top level) is read
    as a single source with id "default".
    """

    topic_raw_data: str = "dhis2.raw.data"
    topic_raw_metadata: str = "dhis2.raw.metadata"
    topic_clean: str = "dhis2.clean.data"
    topic_rejected: str = "dhis2.rejected.data"
    consumer_group: str = "dhis2-clickhouse"

    #: Rows land in the shared connection tables (the `connections:` section);
    #: the `dhis2_*` views over them are created in that section's database.

    #: Re-read this far behind the watermark on every incremental run. Re-read
    #: records are dropped by the stream dedup / collapse in the ReplacingMergeTree.
    overlap_seconds: int = 300
    #: Drop records whose lastUpdated is not newer than what was already streamed.
    dedup: bool = True
    #: Mongo collection holding the watermarks of the old config-driven ingestion;
    #: read once when a source is imported as a DHIS2 connection.
    state_collection: str = "dhis2_ingestion_state"
    #: Import every `sources` entry as a "DHIS2 connection" (Postgres) when the
    #: worker starts, unless one with that `source_id` exists already.
    seed_connections: bool = True

    #: The flat legacy keys. They also seed `sources` when that is empty, and the
    #: `/integration` endpoints read them directly.
    url: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None

    sources: list[DHIS2SourceSettings] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _legacy_single_source(cls, data: Any) -> Any:
        if isinstance(data, dict) and not data.get("sources") and data.get("url"):
            legacy = {k: data[k] for k in ("url", "username", "password") if k in data}
            data = {**data, "sources": [{"id": "default", **legacy}]}
        return data

    def source(self, source_id: str) -> DHIS2SourceSettings:
        for source in self.sources:
            if source.id == source_id:
                return source
        raise KeyError(f"unknown DHIS2 source: {source_id}")


class HttpConnectorSettings(BaseModel):
    """`http_connectors:` section — user-defined HTTP pull connections.

    The connections themselves live in Postgres (`http_connections`) and are
    managed from the `/connections` API; this section only holds what is shared.
    """

    topic_raw: str = "http.raw.records"
    topic_rejected: str = "http.rejected.records"
    consumer_group: str = "http-clickhouse"
    #: Drop records whose key and version (or content) was already streamed.
    dedup: bool = True
    #: Fernet key (urlsafe base64, 32 bytes) encrypting stored tokens and passwords.
    #: Unset: derived from `auth_hmac_secret` — set a real key in production.
    secret_key: Optional[str] = None
    #: Shortest schedule interval a connection may ask for.
    min_interval_minutes: int = 5
    #: Upper bound for a connection's `max_pages`.
    max_pages: int = 10000
    default_timeout: float = 60.0
    #: Refuse URLs resolving to private/loopback addresses (link-local is always refused).
    block_private_networks: bool = False
    #: Records sent back by the "test connection" endpoints.
    test_sample_size: int = 5


class FhirSettings(BaseModel):
    """`fhir:` section — Kafka topics of the FHIR connections' pipeline.

    The connections themselves live in Postgres and are managed from the web app;
    `http_connectors.secret_key`, `min_interval_minutes`, `max_pages` and
    `block_private_networks` apply to them too.
    """

    topic_raw: str = "fhir.raw.resources"
    topic_rejected: str = "fhir.rejected.resources"
    consumer_group: str = "fhir-clickhouse"
    #: Drop resources whose version was already streamed.
    dedup: bool = True


class Hl7Settings(BaseModel):
    """`hl7:` section — the MLLP listener HL7 v2 connections send to, and its pipeline.

    Senders are recognised by the HL7 v2 connections managed in the web app
    (MSH-3 / MSH-4, allowed addresses). A message is acknowledged (`AA`) only once
    it is on Kafka; `AE` asks the sender to resend, `AR` rejects it.
    """

    host: str = "0.0.0.0"
    #: 2575 is the port registered for HL7 over MLLP.
    port: int = 2575
    #: What senders are told to connect to (shown in the web app), e.g. `mllp://hl7.example.org:2575`.
    #: `mllps://` (or `tls://`) says TLS is spoken there, e.g. by a proxy in front of the listener.
    public_address: Optional[str] = None
    #: TLS: PEM certificate and key; unset: plain TCP (keep the port on a private network then).
    tls_cert: Optional[str] = None
    tls_key: Optional[str] = None
    #: Seconds between re-reads of the connections (new senders, stopped ones).
    refresh_seconds: float = 30.0
    #: A connection idle this long is closed.
    idle_timeout_seconds: float = 600.0
    max_message_bytes: int = 4 * 1024 * 1024
    #: Character set of messages that do not declare one (MSH-18 is not interpreted).
    charset: str = "utf-8"
    topic_raw: str = "hl7.raw.messages"
    topic_rejected: str = "hl7.rejected.messages"
    consumer_group: str = "hl7-clickhouse"


class ConnectionsSettings(BaseModel):
    """`connections:` section — the ClickHouse tables every connection shares, and lookups.

    The connections themselves live in Postgres (`connections`); ClickHouse keeps
    a mirror of them next to the data and metadata they pulled, so the three join.
    """

    #: ClickHouse database; defaults to `clickhouse.database`.
    database: Optional[str] = None
    connections_table: str = "connections"
    data_table: str = "connection_data"
    metadata_table: str = "connection_metadata"
    #: Typesense collection holding the metadata of connections with `search_index` on.
    search_collection: str = "connection_metadata"
    #: Seconds a live lookup's answer is cached in Valkey (0: not cached).
    lookup_cache_seconds: int = 300
    #: Most options one lookup returns.
    lookup_max_limit: int = 100
    #: Seconds a live lookup may take.
    lookup_timeout: float = 15.0


class SupersetSettings(BaseModel):
    """`superset:` section — Apache Superset, the dashboard and BI module (`/bi`).

    The browser never learns `url` from the UI build: the API hands it out with a
    guest token or a one-time sign-in link, and only to users allowed to use it.
    """

    #: Superset as the browser reaches it (iframe and "Open Superset").
    url: str
    #: Superset as this API reaches it; defaults to `url`.
    internal_url: Optional[str] = None
    #: Service account the API signs in with (guest tokens, dashboard sync).
    username: str = "smartai"
    password: str = ""
    provider: str = "db"
    #: Shared with the `smartai_superset` module: it redeems sign-in codes with them.
    sso_client_id: str = "superset"
    sso_client_secret: str = ""
    #: Seconds a one-time sign-in code stays valid.
    sso_code_ttl_seconds: int = 60
    #: Superset roles given per level on sign-in: `admin` (dashboards:manage, or an
    #: administrator), `editor` (dashboards:design) and `dashboard_editor` (may only
    #: edit the dashboards it was granted `update`/`design` on; it becomes their owner).
    role_map: dict[str, list[str]] = Field(
        default_factory=lambda: {
            "admin": ["Admin"],
            "editor": ["Alpha", "sql_lab"],
            "dashboard_editor": ["Gamma", "smartai_dashboard_editor"],
        }
    )
    #: Origins allowed to embed a dashboard (empty: any).
    allowed_domains: list[str] = Field(default_factory=list)
    #: Row-level security clauses added to every guest token, by dashboard slug
    #: (`"*"`: every dashboard); `{organization}` and `{username}` are filled in.
    rls: dict[str, list[str]] = Field(default_factory=dict)
    #: Seconds a request to Superset may take.
    timeout: float = 15.0

    @property
    def api_url(self) -> str:
        return (self.internal_url or self.url).rstrip("/")


class PostgresSettings(BaseModel):
    """`postgres:` section of the YAML config (forms: definitions, instances, events)."""

    model_config = ConfigDict(populate_by_name=True)

    host: str = "localhost"
    port: int = 5432
    username: str = Field(default="postgres", validation_alias=AliasChoices("username", "user"))
    password: str = ""
    db_name: str = Field(default="smartai", validation_alias=AliasChoices("db_name", "database"))
    #: Full SQLAlchemy URL; when set it wins over the parts above.
    url: Optional[str] = None
    echo: bool = False

    @property
    def sqlalchemy_url(self) -> str:
        if self.url:
            return self.url
        return URL.create(
            "postgresql+asyncpg",
            username=self.username,
            password=self.password or None,
            host=self.host,
            port=self.port,
            database=self.db_name,
        ).render_as_string(hide_password=False)


class FormsSettings(BaseModel):
    """`forms:` section — the form engine's events and upload limits."""

    #: Kafka topic every form event (created/updated/submitted/transitioned) goes to.
    events_topic: str = "forms.events"
    consumer_group: str = "forms-clickhouse"
    #: ClickHouse destination; `database` defaults to `clickhouse.database`.
    database: Optional[str] = None
    events_table: str = "form_events"
    #: Publish events to Kafka at all (the rows are always written to Postgres).
    publish_events: bool = True
    #: Seconds between two attempts to publish events Kafka did not take.
    relay_interval: float = 30.0
    max_files_per_request: int = 20


class ObservationSettings(BaseModel):
    """`observations:` section — mobile sync, photo uploads and review routing.

    See `smartai.server.lakehouse.service` for how these are used.
    """

    model_config = ConfigDict(populate_by_name=True)

    #: Check the `records:*` permissions carried by the Casdoor token. Turn off
    #: only while the Casdoor application has no such permissions defined yet.
    enforce_permissions: bool = True
    #: Chunk size handed to the client for resumable photo uploads.
    upload_chunk_size: int = 256 * 1024
    #: An upload session unused for this long is gone (GET answers 404).
    upload_session_ttl_seconds: int = 24 * 3600
    #: How long a seen `Idempotency-Key` is remembered.
    idempotency_ttl_seconds: int = 30 * 24 * 3600
    #: How long the latest version of each observation is cached for conflict
    #: checks; after that it is read back from ClickHouse.
    head_ttl_seconds: int = 90 * 24 * 3600
    #: A pushed `seq` not visible in ClickHouse after this long is assumed lost
    #: and stops holding back the `/changes` feed.
    pending_seq_timeout_seconds: float = 300.0
    #: Upper bound on waiting for a per-record lock.
    lock_timeout_seconds: float = 30.0
    #: S3 prefixes (under `aws.image_prefix`) for finished photos and chunk staging.
    photo_prefix: str = "photos"
    staging_prefix: str = "uploads"
    #: Public/CDN base URL for photos; the S3 https URL is used when unset.
    photo_base_url: Optional[str] = None
    #: `/changes` page size cap.
    changes_max_limit: int = 1000
    #: `/records/*` and `/review/batch` only look this far back.
    records_window_days: int = 30
    #: Hard cap on observations read for one `/records/*` or review request.
    records_max_observations: int = 5000
    review_batch_max: int = 100
    #: Review routing thresholds.
    review_low_confidence: float = 0.5
    review_max_accuracy_m: float = 20.0
    review_heavy_edit_ratio: float = 0.5
    #: Category used for a capture whose observations carry none.
    default_category: str = "energy"


class AccessSettings(BaseModel):
    """`auth.access:` — user management (`/auth/admin`) and permission keys."""

    model_config = ConfigDict(populate_by_name=True, extra="allow")

    #: The `application` segment of permission keys (`org:<application>:resource:action`).
    application: str = "smartai"
    #: Group every new user joins when none is chosen.
    default_group: str = "default"
    #: Create default roles, a group and permissions when a form or connection is created.
    auto_provision: bool = True
    #: How long a Casdoor organisation's roles, groups and permissions are cached.
    cache_seconds: int = 30
    #: Casdoor model for new permissions; empty uses Casdoor's built-in RBAC model.
    casdoor_model: str = ""
    #: Casdoor roles (case-insensitive) that may manage users, roles, groups and permissions.
    admin_roles: list[str] = Field(default_factory=lambda: ["admin", "user-admin", "org-admin"])


class MobileAuthSettings(BaseModel):
    """`auth.mobile:` — tokens this API issues to the mobile app (see `smartai.auth.mobile`)."""

    model_config = ConfigDict(populate_by_name=True)

    issuer: str = "smartai"
    audience: str = "smartai-mobile"
    #: Where the token-signing key comes from:
    #:  * "casdoor"   — the Casdoor application's own cert (its private key is
    #:                  downloaded at startup and re-read periodically; see
    #:                  `smartai.auth.jwt_keys`). Nothing to generate or distribute.
    #:  * "file"      — `signing_key_file`.
    #:  * "auto"      — "file" when `signing_key_file` is set, else "casdoor".
    #:  * "ephemeral" — a random key per process; development and tests only.
    signing_key_source: Literal["auto", "casdoor", "file", "ephemeral"] = "auto"
    #: PEM private key (EC P-256 -> ES256, RSA -> RS256, Ed25519 -> EdDSA). Every
    #: worker must share it.
    signing_key_file: Optional[str] = None
    #: Casdoor cert to sign with; default: the one the application is configured with.
    casdoor_cert: Optional[str] = None
    #: Owner of that cert; default: try `auth.org_name`, then "admin" (built-in certs).
    casdoor_cert_owner: Optional[str] = None
    #: How often the Casdoor cert is re-read, so a key rotated in Casdoor is picked up.
    casdoor_key_refresh_seconds: int = 3600
    #: Retired keys (public or private PEM) still accepted while their tokens live.
    verification_key_files: list[str] = Field(default_factory=list)
    access_token_ttl_seconds: int = 900
    #: An expired access token may still be refreshed this long after its `exp`.
    refresh_grace_seconds: int = 7 * 24 * 3600
    #: Absolute session lifetime; after it the user signs in again.
    session_max_age_seconds: int = 30 * 24 * 3600
    #: A just-rotated token may be refreshed again this long (lost response);
    #: after that its reuse is treated as theft and the session is revoked.
    refresh_reuse_window_seconds: int = 30
    #: How often a refresh re-reads the user from Casdoor.
    user_recheck_seconds: int = 300
    #: When Casdoor is unreachable, a user snapshot this recent is still trusted.
    user_stale_ok_seconds: int = 3600
    #: In-process cache of "session still valid" per request (revocation delay).
    session_cache_seconds: float = 5.0
    session_cache_size: int = 10_000
    #: Allowed `redirect_uri`s for the PKCE code exchange. Empty: rely on Casdoor.
    redirect_uris: list[str] = Field(default_factory=list)
    #: Casdoor role name -> app role (enumerator / supervisor / admin).
    role_map: dict[str, str] = Field(default_factory=dict)
    #: Casdoor user field holding the area/project (`properties.<key>` reads a property).
    area_field: str = "properties.area"
    require_email_verified: bool = True
    login_max_failures: int = 5
    login_window_seconds: int = 900
    register_max_per_ip: int = 10
    register_window_seconds: int = 3600
    verify_email_ttl_seconds: int = 48 * 3600
    #: Public URL of `GET /auth/verify-email`; verification mails are not sent when unset.
    verify_email_url: Optional[str] = None
    email_profile: str = "default"
    #: Take the client IP from X-Forwarded-For (only behind a trusted proxy).
    trust_forwarded_for: bool = False
    http_timeout_seconds: float = 10.0


class AuthSettings(BaseModel):
    """`auth:` section — the Casdoor application the API authenticates against."""

    model_config = ConfigDict(populate_by_name=True, extra="allow")

    server: str = ""
    client_id: str = ""
    client_secret: str = ""
    org_name: str = ""
    application_name: str = ""
    #: Path to Casdoor's token-signing certificate (PEM). Optional when mobile
    #: tokens use the Casdoor cert: the certificate is then downloaded with it.
    certificate: Optional[str] = None
    auth_type: str = "casdoor"
    #: Where Casdoor sends the browser back after the web sign-in.
    redirect_uri: Optional[str] = None
    real_name: Optional[str] = None
    mobile: MobileAuthSettings = Field(default_factory=MobileAuthSettings)
    access: AccessSettings = Field(default_factory=AccessSettings)


class MongoSettings(BaseModel):
    """`database:` section (MongoDB: schemas, uischemas, uploads, audit log, DHIS2 watermarks).
    Optional: without it the app runs without MongoDB and those routes answer 503."""

    model_config = ConfigDict(populate_by_name=True)

    url: str = Field(default="localhost", validation_alias=AliasChoices("url", "host"))
    port: int = 27017
    db_name: str = Field(default="alkuiserver", validation_alias=AliasChoices("db_name", "db"))
    user: Optional[str] = Field(default=None, validation_alias=AliasChoices("user", "username"))
    password: Optional[str] = None
    auth_source: Optional[str] = Field(
        default=None, validation_alias=AliasChoices("authSource", "auth_source")
    )
    connection_type: str = Field(
        default="mongodb", validation_alias=AliasChoices("connectionType", "connection_type")
    )
    #: Extra `AsyncMongoClient` keyword arguments; None means "not configured", so
    #: each client can apply its own defaults.
    options: Optional[dict[str, Any]] = None
    encryption: bool = False


class CacheSettings(BaseModel):
    """`cache:` section (Valkey / Redis protocol)."""

    model_config = ConfigDict(populate_by_name=True)

    type: str = "valkey"
    host: str = "localhost"
    port: int = 6379
    username: Optional[str] = Field(default=None, validation_alias=AliasChoices("username", "user"))
    password: Optional[str] = None
    vhost: Optional[str] = None


class OpenSearchSettings(BaseModel):
    """`opensearch:` section."""

    host: str = "localhost"
    port: int = 9200
    username: str = "admin"
    password: str = ""


class SearchSettings(BaseModel):
    """`search:` section (Typesense)."""

    host: str = "localhost"
    port: int = 8108
    protocol: str = "http"
    api_key: Optional[str] = None
    connection_timeout_seconds: float = 2.0


class VectorSettings(BaseModel):
    """`vector:` section (Milvus)."""

    enabled: bool = False
    dimension: int = 4096
    drop_collection: bool = False
    store: Optional[str] = None
    uri: Optional[str] = None
    token: Optional[str] = None
    database: Optional[str] = None
    host: Optional[str] = None
    port: Optional[int] = None
    user: Optional[str] = None
    password: Optional[str] = None


class AISettings(BaseModel):
    """`ai:` section — the LLM backend the NLP query agents call."""

    enabled: bool = False
    host: str = "localhost"
    port: Optional[int] = None
    protocol: str = "http"
    url: Optional[str] = None
    api_key: Optional[str] = None


class AIServerSettings(BaseModel):
    """`ai_server:` section (Ollama)."""

    host: str = "http://localhost:11434"


class APISettings(BaseModel):
    """`api:` section — where the web client lives (sign-in redirects)."""

    server: Optional[str] = None


class SMTPSettings(BaseModel):
    """One profile of the `smtp_settings:` section."""

    server: str
    port: int = 587
    username: Optional[str] = None
    password: Optional[str] = None
    use_tls: bool = True
    timeout: float = 10.0


class _RequiredYamlSource(YamlConfigSettingsSource):
    """The YAML config file; unlike the stock source, a missing file is an error."""

    def __init__(self, settings_cls: type[BaseSettings], yaml_file: str) -> None:
        if not Path(yaml_file).exists():
            raise RuntimeError(
                f"Missing config file: {yaml_file}. Please create the configuration file"
            )
        super().__init__(settings_cls, yaml_file=yaml_file)


class S3ObjectSettings(BaseModel):
    """The subset of S3 config the request handlers need."""

    bucket_name: str = ""
    image_prefix: str = "images"


class AppState:
    """Startup-created singletons stashed on `app.settings` (see `smartai.app.lifespan`)."""

    catalog: RestCatalog
    table_identifier: tuple[str, ...]
    s3: "boto3.client"
    s3_settings: S3ObjectSettings

    def __init__(self) -> None:
        self.catalog = None  # type: ignore[assignment]
        self.table_identifier = ()
        self.s3 = None  # type: ignore[assignment]
        self.s3_settings = S3ObjectSettings()


class Settings(BaseSettings):
    """The whole configuration, merged from (highest priority first):

    1. keyword arguments,
    2. environment variables — `SMARTAI_<SECTION>__<KEY>`, e.g.
       `SMARTAI_CLICKHOUSE__HOST`, `SMARTAI_AUTH__MOBILE__ISSUER`; a whole section
       also takes JSON (`SMARTAI_ORIGINS='["https://app.example.org"]'`),
    3. the YAML config file — only when built with `from_yaml` (`get_base_settings`),
    4. the defaults below.

    Sources are deep-merged, so an environment variable overrides one key of a
    section and keeps the rest of it from the YAML.
    """

    model_config = SettingsConfigDict(
        extra="allow",
        env_prefix="SMARTAI_",
        env_nested_delimiter="__",
        nested_model_default_partial_update=True,
    )

    aws: AWSSettings = Field(default_factory=AWSSettings)
    iceberg: IcebergSettings = Field(default_factory=IcebergSettings)
    broker: BrokerSettings = Field(default_factory=BrokerSettings)
    clickhouse: ClickHouseSettings = Field(default_factory=ClickHouseSettings)
    #: The legacy `dw:` section as written. It also seeds `clickhouse` when that is
    #: absent; `ClickhouseManager` (NLP/analytics) only reads this one.
    dw: Optional[ClickHouseSettings] = None
    observations: ObservationSettings = Field(default_factory=ObservationSettings)
    auth: AuthSettings = Field(default_factory=AuthSettings)
    temporal: TemporalSettings = Field(default_factory=TemporalSettings)
    dhis2: DHIS2Settings = Field(default_factory=DHIS2Settings)
    http_connectors: HttpConnectorSettings = Field(default_factory=HttpConnectorSettings)
    connections: ConnectionsSettings = Field(default_factory=ConnectionsSettings)
    fhir: FhirSettings = Field(default_factory=FhirSettings)
    hl7: Hl7Settings = Field(default_factory=Hl7Settings)
    postgres: PostgresSettings = Field(default_factory=PostgresSettings)
    forms: FormsSettings = Field(default_factory=FormsSettings)
    cache: CacheSettings = Field(default_factory=CacheSettings)
    api: APISettings = Field(default_factory=APISettings)
    ai_server: AIServerSettings = Field(default_factory=AIServerSettings)
    # Optional services: None when their section is absent from the config.
    #: MongoDB (`database:`): schema modules, uploads, audit log. Absent: not connected.
    database: Optional[MongoSettings] = None
    opensearch: Optional[OpenSearchSettings] = None
    search: Optional[SearchSettings] = None
    vector: Optional[VectorSettings] = None
    ai: Optional[AISettings] = None
    superset: Optional[SupersetSettings] = None
    #: SMTP profiles by name (`EmailManager(profile=...)`).
    smtp_settings: dict[str, SMTPSettings] = Field(default_factory=dict)
    #: CORS allowed origins.
    origins: list[str] = Field(default_factory=list)
    #: Key signing the OAuth `state` parameter of the web sign-in.
    auth_hmac_secret: str = "hmacseaseret"

    max_image_bytes: int = 50 * 1024 * 1024  # 50 MB

    @model_validator(mode="before")
    @classmethod
    def _alias_dw_section(cls, data: Any) -> Any:
        """Accept the legacy `dw:` YAML section as `clickhouse:`."""
        if isinstance(data, dict) and data.get("dw") and not data.get("clickhouse"):
            data = {**data, "clickhouse": data["dw"]}
        return data

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        yaml_path = _yaml_path.get()
        if yaml_path is None:
            return (init_settings, env_settings)
        return (init_settings, env_settings, _RequiredYamlSource(settings_cls, yaml_path))

    @classmethod
    def from_yaml(cls, path: Optional[str] = None) -> "Settings":
        """Settings from `path` (default `DEFAULT_CONFIG_PATH`), merged with the environment."""
        token = _yaml_path.set(path or DEFAULT_CONFIG_PATH)
        try:
            return cls()
        finally:
            _yaml_path.reset(token)

    # ── Convenience accessors used by the streaming pipelines ────────────────

    @property
    def kafka_broker(self) -> str:
        return self.broker.servers

    @property
    def kafka_topic_raw(self) -> str:
        return self.broker.topic_raw

    def iceberg_catalog_properties(self) -> dict[str, Any]:
        """PyIceberg REST catalog properties — the single source of truth.

        Gravitino exposes a standard Iceberg REST endpoint, so PyIceberg uses the
        plain `rest` catalog type with S3 credentials for the underlying FileIO.
        """
        props: dict[str, Any] = {
            "type": "rest",
            "uri": self.iceberg.rest_catalog_uri,
            "s3.region": self.aws.region,
            # Without an explicit auth manager PyIceberg falls back to its legacy
            # OAuth2 path and sends a literal `Authorization: Bearer None`, which
            # unauthenticated catalogs (Gravitino included) reject with a 401.
            "auth": {"type": self.iceberg.auth_type},
            # PyIceberg defaults this header to "vended-credentials"; an empty
            # value opts out (see IcebergSettings.access_delegation).
            "header.X-Iceberg-Access-Delegation": self.iceberg.access_delegation or "",
        }
        if self.iceberg.auth_token:
            props["auth"] = {
                "type": self.iceberg.auth_type,
                self.iceberg.auth_type: {"token": self.iceberg.auth_token},
            }
        # PyIceberg sends `warehouse` to /v1/config as a query parameter, and
        # Gravitino resolves it as a *catalog name* — passing the s3:// path there
        # 404s. Table locations are supplied explicitly at create time instead.
        if self.iceberg.rest_warehouse:
            props["warehouse"] = self.iceberg.rest_warehouse
        if self.aws.access_key_id:
            props["s3.access-key-id"] = self.aws.access_key_id
        if self.aws.secret_access_key:
            props["s3.secret-access-key"] = self.aws.secret_access_key
        # Always explicit: the REST server's `defaults` are merged in underneath our
        # properties, and a misconfigured `s3.endpoint` there would break FileIO.
        props["s3.endpoint"] = self.s3_endpoint_url()
        if self.aws.s3_path_style_access:
            props["s3.path-style-access"] = "true"
        if self.iceberg.rest_prefix:
            props["prefix"] = self.iceberg.rest_prefix
        return props

    def warehouse_bucket(self) -> str:
        """Bucket holding the Iceberg warehouse (falls back to `aws.bucket_name`)."""
        location = self.aws.s3_warehouse or self.iceberg.warehouse
        if location.startswith(("s3://", "s3a://")):
            return location.split("://", 1)[1].partition("/")[0]
        return self.aws.s3_bucket_name

    def align_s3_region(self) -> str:
        """Set `aws.region` to the region the warehouse bucket actually lives in.

        AWS answers a request signed for the wrong region with a 301
        PermanentRedirect ("must be addressed using the specified endpoint"),
        which surfaces from Gravitino as an opaque 500 on table creation. S3
        reports the bucket's real region in `x-amz-bucket-region` on HEAD, even
        when the request itself is rejected, so ask before anything writes.
        Skipped for custom endpoints (MinIO-likes), where the region is nominal.
        """
        bucket = self.warehouse_bucket()
        if self.aws.endpoint_url or not bucket:
            return self.aws.region

        from botocore.exceptions import BotoCoreError, ClientError

        client = boto3.client("s3", **self.aws.boto3_kwargs())
        try:
            response = client.head_bucket(Bucket=bucket)
        except ClientError as exc:
            response = exc.response
        except BotoCoreError as exc:
            logger.warning("could not resolve region of bucket %s: %s", bucket, exc)
            return self.aws.region

        headers = response.get("ResponseMetadata", {}).get("HTTPHeaders", {})
        actual = headers.get("x-amz-bucket-region")
        if actual and actual != self.aws.region:
            logger.warning(
                "aws.region is %s but bucket %s is in %s; using %s. Fix aws.region "
                "in the config (and s3-region on the Iceberg REST server).",
                self.aws.region,
                bucket,
                actual,
                actual,
            )
            self.aws.region = actual
        return self.aws.region

    def s3_endpoint_url(self) -> str:
        """Explicit S3 endpoint, so a bad server-side default can't win."""
        return self.aws.endpoint_url or f"https://s3.{self.aws.region}.amazonaws.com"

    # ── Iceberg table locations ──────────────────────────────────────────────

    def iceberg_table_location(
        self, table: Optional[str] = None, namespace: Optional[str] = None
    ) -> str:
        """`s3://` location of an Iceberg table under the configured warehouse."""
        ns = namespace or self.iceberg.namespace
        name = table or self.iceberg.table
        return f"{self.iceberg.warehouse.rstrip('/')}/{ns}/{name}"

    def s3_http_url(self, s3_uri: str) -> str:
        """Turn `s3://bucket/key` into the HTTP URL ClickHouse's S3 reader wants.

        ClickHouse resolves an `s3://` URI against AWS itself, which is wrong for
        MinIO-style stores, so the configured endpoint is always spelled out.
        Path-style addressing is used whenever a custom endpoint is configured.
        """
        if not s3_uri.startswith("s3://"):
            return s3_uri
        bucket, _, key = s3_uri[len("s3://") :].partition("/")
        endpoint = self.s3_endpoint_url().rstrip("/")
        if self.aws.endpoint_url or self.aws.s3_path_style_access:
            return f"{endpoint}/{bucket}/{key}".rstrip("/")
        scheme, _, host = endpoint.partition("://")
        return f"{scheme}://{bucket}.{host}/{key}".rstrip("/")

    def iceberg_table_http_url(
        self, table: Optional[str] = None, namespace: Optional[str] = None
    ) -> str:
        """HTTP URL of an Iceberg table, for ClickHouse's `iceberg*` functions."""
        return self.s3_http_url(self.iceberg_table_location(table, namespace))

    def load_iceberg_catalog(self, name: str = "gravitino") -> RestCatalog:
        return RestCatalog(name, **self.iceberg_catalog_properties())


@lru_cache
def get_base_settings() -> Settings:
    """Process-wide settings loaded from the YAML config file."""
    return Settings.from_yaml()

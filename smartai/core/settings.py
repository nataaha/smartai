from __future__ import annotations

import logging
from functools import lru_cache
from typing import Any, Literal, Optional
from urllib.parse import urlsplit

import boto3
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator
from pyiceberg.catalog.rest import RestCatalog
from pydantic_settings import BaseSettings, SettingsConfigDict

from smartai.utils.config import sync_init_config

logger = logging.getLogger(__name__)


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
    mobile: MobileAuthSettings = Field(default_factory=MobileAuthSettings)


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
    model_config = SettingsConfigDict(extra="allow")

    aws: AWSSettings = Field(default_factory=AWSSettings)
    iceberg: IcebergSettings = Field(default_factory=IcebergSettings)
    broker: BrokerSettings = Field(default_factory=BrokerSettings)
    clickhouse: ClickHouseSettings = Field(default_factory=ClickHouseSettings)
    observations: ObservationSettings = Field(default_factory=ObservationSettings)
    auth: AuthSettings = Field(default_factory=AuthSettings)

    max_image_bytes: int = 50 * 1024 * 1024  # 50 MB

    @model_validator(mode="before")
    @classmethod
    def _alias_dw_section(cls, data: Any) -> Any:
        """Accept the legacy `dw:` YAML section as `clickhouse:`."""
        if isinstance(data, dict) and data.get("dw") and not data.get("clickhouse"):
            data = {**data, "clickhouse": data["dw"]}
        return data

    @classmethod
    def from_yaml(cls, path: Optional[str] = None) -> "Settings":
        data = sync_init_config(path) if path else sync_init_config()
        return cls(**data)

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

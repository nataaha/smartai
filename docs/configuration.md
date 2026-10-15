# Configuration

## The config file

The API reads one YAML file at startup — **`/opt/smartai/config.ini`** (YAML despite the
extension). `docker/config.conf` is the complete, commented reference; copy it and edit.
The API does not start without it. In the Docker image the sample is baked in at that path:
mount your own over it.

| Section | Used by | Key settings |
|---|---|---|
| `origins` | CORS | Origins allowed to call the API — the web app's address(es). |
| <span id="auth"></span>`auth` | Sign-in | Casdoor `server`, `client_id`, `client_secret`, `org_name`, `application_name`, `certificate`; `mobile:` token lifetimes, `role_map`, `area_field`, `redirect_uris`, `verify_email_url`; `access:` permission keys' `application`, `default_group`, `auto_provision`, `cache_seconds`, `admin_roles`. See [Authentication](authentication.md) and [Users & access](user-management.md). |
| `auth_hmac_secret` | Sign-in | Secret for signing OAuth state. |
| `database` | MongoDB (optional) | `url`, credentials. Schema modules, uploads, request audit log (and the watermarks of the earlier DHIS2 ingestion, read once on import). Absent: the app runs without MongoDB and those routes answer 503. |
| `postgres` | Forms, HTTP connections | `host`, `port`, `username`, `password`, `db_name`, or a full SQLAlchemy `url`. The database and its tables are created (and upgraded) at startup. |
| `forms` | Forms | `events_topic`, `publish_events`, `relay_interval`, `max_files_per_request`, ClickHouse `events_table`. |
| `cache` | Valkey/Redis | `host`, port, credentials. Cache and mobile sessions. |
| `aws` | S3 / MinIO | `access_key_id`, `secret_access_key`, `region`, `bucket_name`; `endpoint` and `path_style_access` for MinIO. Form images and mobile photos. |
| `broker` | Kafka | `servers`, credentials, raw topic and consumer group for the lakehouse sink. |
| `clickhouse` | Analytics | Connection, `database`, tables, how Iceberg is read (`source_mode`). |
| `iceberg` | Lakehouse | Gravitino `catalog_uri`, REST settings, `warehouse`, `namespace`, tables. |
| `opensearch` | Search | Connection (legacy sinks). |
| `search` | Typesense | `host`, `port`, `protocol`, `api_key`. |
| `dw` | NLP / analytics | Legacy ClickHouse connection for the NLP query agents; also used as `clickhouse` when that section is absent. |
| `dhis2` | DHIS2 | Topics of the DHIS2 pipeline. `url`/`username`/`password` or `sources` are imported as DHIS2 connections when the worker starts (`seed_connections`); after that they are managed in the web app. See [DHIS2 connections](connections.md#dhis2-connections). |
| `temporal` | Orchestration | `address`, `namespace`, `task_queue`. |
| `http_connectors` | Connections | Kafka topics, `secret_key` encrypting stored credentials, `min_interval_minutes`, `block_private_networks`. Apply to DHIS2 connections too. See [Connections](connections.md#configuration). |
| `fhir` | Connections | Kafka topics and consumer group of the FHIR connections' pipeline. See [FHIR connections](connections.md#fhir-connections). |
| `hl7` | Connections | The MLLP listener HL7 v2 senders push to (`host`, `port`, `public_address`, TLS `tls_cert`/`tls_key`, `refresh_seconds`) and its Kafka topics. See [HL7 v2 connections](connections.md#hl7-v2-connections). |
| `connections` | Connections | The shared ClickHouse tables every connection writes (`database`, `connections_table`, `data_table`, `metadata_table`), the Typesense `search_collection`, and live lookup caching/limits. See [Connections](connections.md#configuration). |
| `superset` | Dashboards | Apache Superset: the browser-facing `url` (only handed to users allowed to use it), `internal_url`, the service account (`username`, `password`), the SSO client (`sso_client_id`, `sso_client_secret`), `allowed_domains`, `role_map`, `rls`. Absent: dashboards are off. See [Dashboards & Superset](superset.md#configuration). |
| `ai`, `ai_server` | NLP | Model server addresses (Ollama). |
| `vector` | Vector search | Embedding `dimension`. |
| `smtp_settings` | Email | Named SMTP profiles (`default`, …) used for verification and notifications. |
| `observations` | Mobile sync | Upload sizes, retention, review thresholds. |

!!! danger "Secrets"
    The config file holds credentials. Keep it out of version control and images you
    publish; in Kubernetes mount it from a Secret.

### Overriding keys from the environment

Any key of the file can be overridden with an environment variable named
`SMARTAI_<SECTION>__<KEY>` (double underscore between levels). The override replaces
that one key and keeps the rest of the section from the file:

```bash
SMARTAI_CLICKHOUSE__HOST=clickhouse.internal
SMARTAI_AUTH__CLIENT_SECRET=...
SMARTAI_AUTH__MOBILE__ACCESS_TOKEN_TTL_SECONDS=600
SMARTAI_ORIGINS='["https://app.example.org"]'   # lists and whole sections as JSON
```

Priority, highest first: environment, config file, built-in defaults. Every component
reads these merged settings, so an override applies everywhere.

## Environment variables

### API

| Variable | Default | Purpose |
|---|---|---|
| `SMARTAI_EXTRAS` | `server` | Optional extras `bootstrap.sh` installs (space separated; empty for core only). |
| `SMARTAI_UI_DIR` | `ui/dist` | Where the API finds the web app build to serve at `/ui/`. |
| `PURGE_CACHE` | unset | When set, `bootstrap.sh` clears the uv cache after syncing. |

### Web app (build time)

Vite reads these when the app is **built** (or when `pnpm dev` starts):

| Variable | Default | Purpose |
|---|---|---|
| `VITE_API_URL` | same origin | The API's address, e.g. `https://api.example.org`. Needed when the app is hosted apart from the API (GitHub Pages, a CDN). |
| `VITE_API_PROXY` | `http://localhost:5000` | Dev server only: where `/forms` and `/auth` are proxied. |
| `VITE_API_TOKEN` | unset | Development only: a bearer token used when nobody is signed in. Never set it for a public build. |

When the app and the API are on different origins, add the app's origin to `origins:` and
its URL to the Casdoor application's **Redirect URLs**.

# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project overview

SmartAI ("Bombeke Beyond Data Platform" / ALKIP Smart AI) is a FastAPI application that acts as a data
integration and AI platform: streaming ingestion from REST/SQL/NoSQL/Kafka sources into a lakehouse
(Iceberg/ClickHouse/OpenSearch/DuckDB), DHIS2 health-data integration, vector search (Milvus/Typesense),
LLM-backed NLP querying (LangChain/Ollama), and dynamic schema/form/UI-schema management for
building data capture apps. Package name is `smartai`, entry point is `smartai.app:app`.

## Commands

Dependency management and running use `uv` (Python >=3.13, dependencies pinned in `uv.lock`).
The core dependencies cover the API, the Temporal worker and the pipelines. Feature-specific
libraries are optional extras in `pyproject.toml`: `nlp` (LangChain/Ollama/OpenAI, `/gateways`),
`nlp-local` (+ transformers/torch), `vector` (Milvus/docarray, `/analytics`), `pdf` (WeasyPrint),
`server` (= nlp + vector + pdf), `ml` (the standalone vision/ML code in `smartai/api`,
`smartai/service.py`), `sinks` (DuckDB/OpenSearch/Polars legacy sinks and migration scripts),
`geoip`, `keycloak`. Code using an extra imports it lazily via `smartai.utils.optional.require`, and
routes answer 503 naming the extra when it is missing — never import an optional library at module
level in anything reachable from `smartai.app`. `bootstrap.sh` installs the extras in
`SMARTAI_EXTRAS` (default `server`). Valkey (`valkey` package) is the only Redis-protocol client.

```bash
uv sync --frozen                 # core + dev group, exactly as locked
uv sync --frozen --extra server  # + what every API route uses (nlp, vector, pdf)
uv run pytest                    # run the test suite
uv run pytest tests/test_app.py  # run a single test file
uv run pytest tests/test_app.py::test_missing_headers  # run a single test
```

Run the app locally the same way the container does (`bootstrap.sh`): it syncs deps, migrates any
per-type connection tables in ClickHouse into the shared ones, starts the Temporal worker, the DHIS2,
form events, HTTP, FHIR and HL7 v2 connection pipelines, the MLLP listener, then starts the FastAPI app under Granian.

```bash
./bootstrap.sh
# or individually:
uv run python -m smartai.connectors.migrate         # dhis2_data/dhis2_metadata/http_records/... -> shared tables (idempotent)
uv run python -m smartai.orchestration.worker       # Temporal worker (DHIS2 + HTTP connection -> Kafka fetches)
uv run python -m smartai.connectors.dhis2.pipeline  # QuixStreams: Kafka -> ClickHouse
uv run python -m smartai.connectors.forms.pipeline  # QuixStreams: form events -> ClickHouse
uv run python -m smartai.connectors.http.pipeline   # QuixStreams: HTTP connection records -> ClickHouse
uv run python -m smartai.connectors.fhir.pipeline   # QuixStreams: FHIR connection resources -> ClickHouse
uv run python -m smartai.connectors.hl7.listener    # MLLP listener (port 2575) HL7 v2 senders push to
uv run python -m smartai.connectors.hl7.pipeline    # QuixStreams: HL7 v2 messages -> ClickHouse
uv run granian --interface asgi --host 0.0.0.0 --port 5000 --workers 1 smartai.app:app
```

Docker/compose helpers live in `docker/` (`docker-compose.yml` for the Valkey/Redis-protocol cache, `docker-compose-kafka.yaml` for
Kafka, `docker-compose-temporal.yaml` for Temporal, `docker-compose-superset.yaml` for Superset, `kafka-deployment.yaml` for k8s). `Dockerfile` builds the production image; CI
(`.github/workflows/docker.yaml`) builds and pushes it on pushes to `master`/`dev`, tagging with the
version read from `pyproject.toml`; `.github/workflows/superset.yaml` does the same for the Superset image (`docker/superset/` → Docker Hub `<DOCKERHUB_USERNAME>/smartai-superset`).

The web app lives in `ui/` (pnpm 11+, pinned by `packageManager`; Vite, Vitest, React Hook Form, Zod,
TanStack Query, Tailwind). Use pnpm only — `ui/pnpm-lock.yaml` is the lockfile and a `preinstall`
guard refuses npm/yarn; never add a `package-lock.json`. Likewise Python is uv-only: `uv add`/`uv run`,
no `pip install` or `requirements*.txt`.

```bash
cd ui && pnpm install
pnpm dev           # app; proxies /forms, /connections, /bi, /auth and /site to http://localhost:5000 (VITE_API_PROXY overrides)
pnpm test          # vitest
pnpm build         # tsc --noEmit + vite build
```

FastAPI serves the build (`ui/dist`, or `SMARTAI_UI_DIR`) as static files at `/ui/` when it exists
(`app.py`; skipped with a log line otherwise). Vite builds with `base: "./"` and the demo uses hash
routing, so no SPA fallback is needed. The `Dockerfile` builds it in a Node stage (pnpm via corepack) into `/app/ui/dist`.

Documentation is a MkDocs Material site (`mkdocs.yml`, `docs/`; `uv run --group docs mkdocs serve`,
the `docs` dependency group in `pyproject.toml`). `.github/workflows/pages.yaml` tests the API and UI, builds the docs with `--strict`
plus the UI (`VITE_API_URL` from the `SMARTAI_API_URL` repo variable) and deploys both to GitHub
Pages from `master` — docs at the site root, the web app under `/app/`. Update the docs when
changing setup, configuration or user-facing behaviour.

There is no configured linter/formatter (no ruff/black/mypy config) — match existing code style.

## Code rules

- **All Python code must comply with Pydantic (v2).** Model structured data — request/response bodies,
  config sections, records passed between functions, processes or services, workflow/activity inputs
  and outputs — as `pydantic.BaseModel` (or `pydantic-settings` for configuration), not as
  `dataclasses`, `TypedDict`, `NamedTuple` or untyped dicts. Validate external input at the boundary
  with `model_validate`, serialise with `model_dump`/`model_dump_json`, and use the v2 API only
  (`ConfigDict`, `field_validator`, `model_validator` — no `class Config`, `@validator` or `.dict()`).

## Configuration

The app reads a single YAML config file at startup via `smartai/utils/config.py`
(`init_config`/`sync_init_config`), from the path `/opt/smartai/config.ini` (YAML despite the `.ini`
extension; overridable by passing a path). `docker/config.conf` is the reference/sample layout — it
defines `auth` (Casdoor), `broker` (Kafka), `temporal`, `database` (MongoDB, optional: absent = not connected), `postgres` (forms), `forms`, `opensearch`, `cache` (Valkey), `ai`/`ai_server`
(Ollama), `smtp_settings`, `dhis2`, `http_connectors`, `connections` (the shared ClickHouse tables,
lookups), and CORS `origins`. `smartai/core/settings.py` (`Settings`, a `pydantic-settings` model with one sub-model per
section) loads it through `Settings.from_yaml` / the cached `get_base_settings()` (which
`get_app_settings()` returns), merged with `SMARTAI_<SECTION>__<KEY>` env overrides; a bare
`Settings()` reads no file (tests). Everything reads config through these; don't add new
`sync_init_config()` callers.
Missing config file raises at startup — the file must exist before the app can boot.

## Architecture

### App composition and lifecycle

`smartai/app.py` is the single FastAPI composition root: it builds the `FastAPI` app, wires
CORS/Session/Audit middleware, mounts a `FastApiMCP` server, and includes one `APIRouter` per feature
module (schemas, uischemas, metadata, alkuistore, integration, uploads, email, analytics, gateways,
lakehouse, tasks, forms, connections, bi, auth/users, auth/admin). The `lifespan` context manager does most of the heavy startup work: bootstraps an
Iceberg REST catalog via Gravitino (`smartai/core/bootstrap_gravitino.py`), creates the observation table
if missing, connects Mongo (only when `database:` is configured; a failure does not block boot, `app.db_client` stays None, `get_mongo_client` and unconfigured Beanie documents answer 503)/Valkey/ClickHouse/Typesense/S3 clients (Milvus on first use) and stashes them directly on
`app.<name>_client` attributes, and kicks off the audit buffer flush task. It does not wait on Temporal: the
`/tasks` router (`smartai/server/tasks/`) connects to it lazily.

### Dependency injection pattern

`smartai/core/dependencies.py` is the central FastAPI dependency registry. Two flavors of provider
coexist: plain factory functions (`get_httpx_manager()`, `get_clickhouse_manager()`, etc. — construct a
fresh manager) and `Request`-based accessors (`get_mongo_client(request)`, `get_cache_client(request)`,
etc. — read the singleton attached to `app.state`/`app.<x>_client` during `lifespan`). Route handlers
depend on the `Request`-based accessors to reuse the shared connections created at startup.

### Feature module layout (`smartai/server/*`)

Most feature areas under `smartai/server/` (`schemas`, `uischemas`, `metadata`, `uploads`, `integration`,
`alkuistore`) follow the same file-per-concern convention — copy this shape when adding a new module:

- `router.py` — FastAPI `APIRouter` and endpoint definitions
- `schemas.py` — Pydantic request/response models
- `models.py` — persistence models (Mongo/Beanie documents, etc.)
- `service.py` — business logic called from the router
- `dependencies.py` — module-scoped FastAPI dependencies
- `config.py` / `constants.py` — module-specific settings and constants
- `exceptions.py` — module-specific exception types
- `utils.py` — helper functions

Not every module fills in every file (many are stubs); `uischemas` and `schemas` are the most complete
examples to read first. `smartai/core/base_router.py` also provides a generic `CRUDRouter[T, TCreate,
TUpdate]` for straightforward SQLModel/Mongo CRUD endpoints.

### Streaming / connectors (Kafka via QuixStreams)

Two related but distinct pipeline stacks exist:

- `smartai/connectors/` — the newer pipeline framework. `sources/producer.py` (`RecordProducer`) publishes
  records (e.g. mobile image captures) onto Kafka using a `quixstreams.Application`; `pipelines/*_sink.py`
  (`clickhouse_sink.py`, `iceberg_sink.py`, `lakehouse_sink.py`) consume and sink into ClickHouse or the
  Iceberg lakehouse. `sink_config.py` centralizes sink configuration.
- `smartai/database/streaming.py` — legacy `StreamingTaskApp` (a `quixstreams.Application` subclass);
  the DuckDB/OpenSearch sinks next to it (`duckdb_sink.py`, `opensearch_sink.py`) are no longer wired
  to a pipeline. DHIS2 now flows through the stack described below.

### Connections: registry, shared ClickHouse tables, form lookups

A **connection** is a row of the Postgres registry `connections` (`DataConnection`; runs in
`connection_runs` — `rename_legacy_connection_tables` renames the old `http_connections` /
`http_connection_runs` before `create_all`): `type` (`http`/`dhis2`), `usage` (`pull`: scheduled
pulls; `forms`: form lookups only, never scheduled; `both`), `source` (URL), `search_index`.
Whatever the type, data lands in three shared ClickHouse tables, defined once in
`smartai/connectors/tables.py` (`connections:` config section):

- `connections` — mirror of the registry (`ReplacingMergeTree(updated_at, deleted)`), written by
  the API (`smartai/server/connections/warehouse.py`, `ConnectionWarehouse`) and reconciled by
  the worker on start.
- `connection_metadata` — reference objects keyed `(connection_id, resource, id)`.
- `connection_data` — facts keyed `(connection_id, data_type, record_key)`.

Both keep the source record whole in a native `JSON` `payload` (ClickHouse >= 25.3) plus a few
promoted columns, `ReplacingMergeTree(last_updated, deleted)`. Never add per-type or
per-connection tables: per-type shapes are views (`dhis2_*` in `dhis2/schema.py`; an HTTP
`mapping` is a view from `http/schema.mapping_view_sql`). `connectors/pipelines/connection_sinks.py`
builds the shared sinks; `connectors/search_index.py` mirrors the metadata of `search_index`
connections into Typesense. `connectors/migrate.py` (run by `bootstrap.sh`) moves the earlier
`dhis2_data`/`dhis2_metadata`/`http_records`/mapped tables and the old `dhis2` database's
`/sync-data` tables into the shared ones and drops them.

Form fields query a connection (`usage` forms/both) through `GET /connections/{id}/lookup`
(`smartai/server/connections/lookup.py`, `LookupService`): `live` (DHIS2 metadata API or an HTTP
connection's `lookup` spec; Valkey-cached), `cache` (ClickHouse `connection_metadata`) or `index`
(Typesense). `GET /connections/lookups` lists them for the form builder. In the form DSL a
`DataSource` of `type: "connection"` backs a `search` component (`ui/src/forms/fields/SearchField.tsx`)
or a select; `UIField.lookup` makes a text field a remote validator. `FormService._resolve_lookups`
re-checks submitted values on save (a source that cannot be asked only blocks a submission).

### DHIS2 connections (Temporal + QuixStreams)

DHIS2 is polled, not streamed. A DHIS2 source is a **"DHIS2 connection"** — a row of the
connections table (`type = 'dhis2'`), managed in the web app like the HTTP connections below.
Temporal owns the finite part, QuixStreams the continuous part:

- `smartai/connectors/dhis2/models.py` — `Dhis2ConnectionSpec` (server, user, `source_id` tagging
  every row, data sets/programs/org units, `streams` = minutes per `data`/`tracker`/`metadata`,
  0 = off, tuning) and the Pydantic workflow I/O (sandbox-safe).
- `smartai/orchestration/` — `workflows.py` (`Dhis2PullWorkflow`: begin run → fetch+publish since
  the stream's watermark → finish run, advancing it; `Dhis2BackfillWorkflow`: a period range month
  by month), `activities.py`, `schedules.py` (`dhis2-<id>-<stream>` per enabled stream), `worker.py`.
  Workflows reference activities by name, to stay sandbox-safe.
- `smartai/connectors/dhis2/source.py` — `DHIS2Source`, a QuixStreams `Source` that fetches one job's
  window via `DHIS2ClientManager` and produces it to `dhis2.raw.data` / `dhis2.raw.metadata`. The
  `run_dhis2_source` activity loads the connection (password included) and runs it in a spawned
  process (QuixStreams needs a main thread).
- `smartai/connectors/dhis2/pipeline.py` — the always-on app: normalise → validate (rejects to
  `dhis2.rejected.data`) → stateful dedup → `dhis2.clean.data` → the shared `connection_data` /
  `connection_metadata` sinks (+ Typesense).
- `smartai/connectors/dhis2/schema.py` — the envelope (carries `connection_id`), the normalisers
  into shared-table rows and the `dhis2_*` Superset views; `state.py` only reads the watermarks
  the old MongoDB-based ingestion left.
- `smartai/server/connections/seed.py` — on worker start, imports each `dhis2.sources` entry (or the
  flat legacy keys, as `default`) as a "DHIS2 connection" unless one with that `source_id` exists,
  copying the old Mongo watermarks (`dhis2.seed_connections: false` turns it off).

Watermarks are per stream on the connection row (`watermarks` JSON), in the DHIS2 server's local
clock (`/system/info` `serverDate`), because that is what `lastUpdated` filters compare against.
Topics stay under `dhis2:`. Run a stream by hand with `POST /connections/{id}/run?stream=…`,
backfill with `POST /connections/{id}/backfill`; `GET /tasks/{workflow_id}` reads status
(`smartai/server/tasks/`).

### HTTP connections (generic HTTP pull → ClickHouse)

The DHIS2 split, generalised to any JSON API, stored and managed the same way
(`docs/connections.md`). "HTTP connection" (`type = 'http'`) and "DHIS2 connection" share the
tables, the `/connections` API, permissions, run history and the UI:

- `smartai/connectors/http/` — `models.py` (`ConnectionSpec`: request, auth, records path,
  pagination none/page/offset/cursor/next_link, incremental watermark, `target` (data or
  metadata table, resource, promoted fields), optional `TableMapping` (a typed view), optional
  `lookup` (live search request for forms), retries; plus the Pydantic workflow I/O —
  sandbox-safe), `client.py` (`HttpPullClient`: auth, paging, tenacity retries,
  link-local/private address guard, `lookup`), `source.py` (QuixStreams source run in a spawned
  process via `activities.run_in_process`), `schema.py` and `pipeline.py` (records into the
  shared tables as `target` says).
- `smartai/server/connections/` — `/connections` router/service for both types (`type` picks
  `ConnectionSpec` or `Dhis2ConnectionSpec`); tables `connections` and `connection_runs`
  (`upgrade_connection_tables` adds `type`/`watermarks`/`usage`/`source`/`search_index`/`stream`
  to older databases); `warehouse.py` (ClickHouse mirror, views, metadata search), `lookup.py`
  (form lookups); `store.py`
  is what the Temporal activities use. Permissions are
  Casdoor `workflow:view|create|update|delete|run` (`workflow:*`, role `workflow-admin`,
  admins); connections are scoped to the organisation like forms.
- `smartai/orchestration/` — `HttpPullWorkflow`; schedule `http-<id>` per connection. Schedules of
  both types are kept in step by the API (`ConnectionScheduler`) and reconciled on worker start
  (`ensure_connection_schedules`, which also deletes orphaned `http-*`/`dhis2-*` schedules).
  The Temporal client uses the Pydantic data converter.
- Secrets are Fernet-encrypted (`smartai/core/security/secrets.py`, key
  `http_connectors.secret_key`) and handed by the activity straight to the source process —
  never into Temporal history.
- UI: `ui/src/connections/` (client, hooks, zod editor schemas: `schema.ts` HTTP, `dhis2.ts` DHIS2)
  and `ui/src/app/connections/` (list, detail, `ConnectionEditor` / `Dhis2ConnectionEditor`,
  `formParts.UsageFields`),
  "Integrations" in the sidebar gated on `GET /connections/me`, with "New HTTP connection" and
  "New DHIS2 connection" (`#/connections/new?type=dhis2`).

### FHIR connections (FHIR R4 REST pull)

`type = 'fhir'`, a single-watermark pull like HTTP: `smartai/connectors/fhir/` — `models.py`
(`FhirConnectionSpec`: base URL, auth none/basic/bearer/client_credentials (SMART Backend
Services), `resources` = FHIR searches each landing in data or metadata (administrative types →
metadata by default), `value_sets` for coded form fields; `FhirRuntime`; sandbox-safe),
`client.py` (`FhirClient`: Bundle paging via `next` links, `_lastUpdated=gt…`, token fetch,
`search`, `ValueSet/$expand`, address guard), `source.py` (spawned QuixStreams source; the next
watermark is the server's `Date` of the first answer), `schema.py` (rows of the shared tables:
item = coded concept, location, value[x], clinical time; `fhir_*` views) and `pipeline.py`
(topic `fhir.raw.resources`, `fhir:` config). `FhirPullWorkflow` / `begin|run|finish_fhir_pull`
reuse the HTTP run models (`_single_watermark_pull`), schedule `fhir-<id>`. Live lookups search
resources (`name:contains`, `_id`, `partof`) or expand a ValueSet (resource `ValueSet:<url>`);
stored lookups only cover metadata resources. `smartai/connectors/views.py` collects every view
(`dhis2_*`, `fhir_*`). UI: `ui/src/connections/fhir.ts`, `ui/src/app/connections/FhirConnectionEditor.tsx`.
HL7 v2 is the next section.

### HL7 v2 connections (MLLP push)

`type = 'hl7v2'`: a sender pushing to the MLLP listener, so no schedule, runs, secret or
Temporal. `smartai/connectors/hl7/` — `models.py` (`Hl7ConnectionSpec`: sending application /
facility (MSH-3/4, at least one), `allowed_peers` CIDRs, `message_types`, `store_raw`; `Sender`,
`Activity`), `parser.py` (stdlib parser in the standard's field numbering, unescaping, HL7
timestamps, original-mode `ack`, MLLP `frame`/`iter_frames`), `listener.py` (asyncio server on
`hl7.port`; match sender → Kafka `hl7.raw.messages` → `AA`; `AE` when Kafka fails, `AR`
otherwise; re-reads senders and writes back last message via `ConnectionStore.hl7_senders` /
`record_hl7_activity` every `hl7.refresh_seconds`), `schema.py` (rows: one per message, one per
OBX, the PID patient as metadata; `hl7_*` views) and `pipeline.py`. `POST /connections/{id}/test`
takes a `sample_message`. UI: `ui/src/connections/hl7.ts`, `ui/src/app/connections/Hl7ConnectionEditor.tsx`.

### Dashboards / BI (`smartai/server/bi/` + `docker/superset/` + `ui/src/bi/`)

Superset is the BI module (`docs/superset.md`, config `superset:`, optional: absent = off).
`bi_dashboards` (Postgres) is the registry, filled by `POST /bi/dashboards/sync` (which turns
embedding on and provisions `dashboard-<slug>-*` roles via `schedule_default_access`); access is
Casdoor grants on `dashboards[:<slug>]` (`service.can_read/can_edit/can_design/can_manage`).
`POST /bi/dashboards/{slug}/embed` returns the Superset URL + a guest token (`client.py`,
service account); the URL is never in the UI build. SSO: `POST /bi/sso` stores a one-time
`SsoTicket` in Valkey and returns `{superset}/smartai/sso?code=`; the `smartai_superset` security
manager (`docker/superset/`, Superset 6 image built and pushed to Docker Hub by
`.github/workflows/superset.yaml`, pulled by `docker-compose-superset.yaml`) redeems it at
`POST /bi/sso/token` (client credentials, `sso_router`, no user auth), syncs the user's roles
(`role_map`) and dashboard ownership, and sends its own `/login/` back to the app's
`#/bi/setup?open=1`. UI: `ui/src/bi/` (client, hooks), `ui/src/app/bi/` (`DashboardsPage` tabs or
drop-down + `EmbeddedDashboard`, `BiSetupPage`), "Dashboards" in the sidebar gated on `GET /bi/me`.

### Forms (`smartai/server/forms/` + `ui/`)

A versioned form-definition system, stored in **PostgreSQL** (SQLModel, JSONB) — unlike the older
Mongo-backed `schemas`/`uischemas` modules. One definition document (`schemas.py`,
`FormDefinitionSpec`, `formEngine` 1.0, camelCase JSON) holds four separate concerns: `data.schema`
(JSON Schema, the authoritative validation), `ui` (components, responsive grid, steps/tabs, tables),
`rules` (visibility / validation / calculation) and `workflow` (state machine with an authorization
per transition).

- `expressions.py` — the JSON expression language (no `eval`). `ui/src/forms/expressions.ts` is the
  same evaluator in TypeScript; both run `spec/expression_cases.json`, so add a case there when
  changing either. Same pairing for the rule pass: `utils.py` (`apply_rules`, `validate_data`,
  `authorize`) ↔ `ui/src/forms/rules.ts` / `validation.ts`. The client validates for UX; the server
  recomputes calculated fields, drops hidden ones and validates again.
- `models.py` — `form_definitions` (unique `form_key`+`version`; a published version never changes),
  `form_instances` (pinned to the version they were filled in with; workflow state on the row),
  `form_events` (audit trail **and** Kafka outbox), `form_files`.
- `service.py` (`FormService`, one session per request) and `router.py` (`/forms`, incl.
  `GET /forms/{id}/runtime`: the definition resolved for the caller — permissions, open transitions,
  data; `GET /forms/me|inbox|mine` for the navigation, across forms).
- Identity is Casdoor's (`utils.user_context`): organisation = the token's `owner` (`organization`
  on mobile tokens), roles, groups (`org/name` and `name` both match), permissions. Forms and
  instances carry an `organization`: designers (`form-designer` role or `forms:design` permission,
  plus admins) author their own organisation's forms; admins of a `GLOBAL_ORGANIZATIONS` org author
  shared forms (`organization` NULL) and see every organisation. Reviewers only see submissions of
  their own organisation. `models.upgrade_form_tables` adds columns to existing databases.
  `GET /auth/directory` lists the organisation's Casdoor roles and groups for the builder's pickers.
- Images: `POST /forms/files` checks the bytes with Pillow, stores them in S3 via `AWSS3Manager`
  (content-addressed under `forms/`), and form data holds `FileRef`s; `GET /forms/files/{id}/content`
  serves them behind auth (the UI shows them from blob URLs).
- Sub-forms: a definition's `subforms` lists child forms whose instances carry `parent_id`
  / `parent_form_key` (a patient profile's lab requests). `standalone: false` children are
  only created with a parent; a `component: "subform"` step shows a link's records
  (`ui/src/forms/layout/SubformSection.tsx`, each record a `FormRenderer` in a `Modal`
  portal). Whoever sees the parent sees its children (`FormService._sees`). `reference`
  fields/columns hold a sibling's id, checked in `_resolve_references`
  (`utils.references`); `DELETE` refuses while children or links exist. Installable
  bundles live in `spec/samples/<name>/` (`bundle.json` + definitions; `samples.py`,
  `POST /forms/samples/{name}`). `migrate_accreditation.py` is the one-time move of the legacy
  `/alkuistore` accreditation records into the `accreditation` sample's forms. Tables with `props.editMode: "dialog"` edit rows in a pop-up.
- `events.py` — `FormEventRelay` (started in `lifespan`) ships unpublished `form_events` rows to the
  `forms.events` topic; `smartai/connectors/forms/pipeline.py` sinks the topic into ClickHouse
  `form_events`.
- The DSL models must not produce a recursive JSON Schema: `fastapi-mcp` inlines every `$ref` of the
  OpenAPI document at import time (see `NestedAuthorizations` in `schemas.py`).
- `ui/src/forms/` is the renderer library (`FormRenderer`, component `registry.tsx`, query hooks,
  `ImageUploadField`). `ui/src/app/` is the app: landing page, sign-in via `/auth` (`ui/src/auth/`),
  the workspace (`workspace/Shell.tsx` sidebar: overview, inbox, my submissions, forms by category,
  design) and the form builder (`designer/`; `model.ts` edits the definition document in place, so
  anything the builder does not understand survives a save). `.gitignore` ignores `*.ts` and `lib/` globally —
  `ui/**/*.ts` is re-included, and don't name a folder `lib`.
- Tests: `tests/test_forms_*.py` run the router on SQLite (`aiosqlite`, dev dependency) with fakes
  for S3 and Kafka.

### Site settings (`smartai/server/site/` + `ui/src/site/`)

Platform-wide, public texts: `GET /site/settings` (no auth; the web app reads it before sign-in),
`PUT /site/settings` only for `manages_all_organizations` (never a tenant admin), one
`site_settings` row (key `site`, JSONB). `SiteSettings` is plain text only (bounded lengths,
`extra="forbid"`, no control/format characters); the UI renders it as text — never add HTML,
URLs or images to it. `landing_page: login` makes `#/` go to `#/login` (`App.tsx` `Home`).
UI: Administration → Platform settings (`ui/src/app/admin/SiteSettingsPage.tsx`, `#/admin/settings`).

### Users & access (`smartai/auth/admin/` + `ui/src/admin/`, `ui/src/app/admin/`)

User management over Casdoor's model under `/auth/admin` (`docs/user-management.md`).
`smartai/auth/permissions.py` is the key grammar `org:app:resource[:sub]:action` (Casdoor
permission resources × actions; `*`, sub-resource coverage, `manage`, deny wins);
`smartai/auth/access.py` (`AccessResolver`, on `app.access_resolver`, built from
`mobile_auth.casdoor`) resolves user → groups (+ parents) → roles (+ included) →
permissions per organisation, cached `auth.access.cache_seconds`. `admin/service.py`
keeps Casdoor's one-sided relations in step (user.groups, role.users/groups/roles,
permission.users/groups/roles); `admin/provisioning.py` creates default roles, a team group and
permissions per form/connection (scheduled by the forms/connections create routes via
`schedule_default_access`) and the organisation defaults. `get_form_user` fills
`UserContext.grants` (excluded from responses); `forms/utils.has_grant` and
`connections/service.has_permission` honour them. UI: Administration → Users & access
(`#/admin/<section>/<item>`), drawers in `ui/src/app/admin/parts.tsx`; the sidebar
sections fold and Ctrl/⌘ K opens `workspace/QuickSwitcher.tsx`.

### Auth & security

Two auth layers exist side by side: Casdoor (`smartai/auth/`, `smartai/connection/api_client_manager.py`,
OAuth-style `/login` and `/callback` in `app.py`) and Keycloak (`fastapi_keycloak_middleware`, configured
but not currently attached to the app — see the commented-out `setup_keycloak_middleware` call in
`app.py`). `smartai/core/security/` implements a more involved device/proof-of-possession auth scheme
across many small single-purpose files — `device.py`, `pop.py`, `attestation.py`, `tokens.py`,
`refresh.py`, `revocation.py`, `risk.py`, `jwt.py`, `tenants.py`, `policy.py`, `geoip.py` — read `pop.py`
and `middleware_pop.py` together to understand the request-verification flow.

### Data layer

`smartai/connection/` holds one manager class per external system (Mongo, Postgres, ClickHouse,
Valkey via `cache_manager.py`, Typesense, DHIS2 (both HTTPX and ClickHouse-sync flavors), Drupal, email,
USSD, S3/`storage_manager.py`). `smartai/database/` holds sink/index implementations (DuckDB, OpenSearch,
StarRocks, Milvus vector index) plus the DHIS2/streaming glue described above. Vector/embedding search
uses Milvus (`smartai/database/vector.py`, `index/milvus_document_index.py`) and is also exposed via
`smartai/api/embeddings/` and `smartai/api/searchVector.py`.

### Other notable pieces

- `smartai/api/` — standalone endpoints for vision/detection (YOLO/ONNX via `detect.py`), video streaming,
  text-to-image, embeddings, and a TensorRT-LLM model wrapper (`trt_llm_models/`) — separate from the
  `smartai/server/*` routers included in `app.py`.
- `smartai/core/nlp/` — LLM-backed natural-language query agents over the data layer (LangChain +
  Ollama/OpenAI/Anthropic/DeepSeek/Gemini backends per `pyproject.toml` dependencies).
- `smartai/telecom/` — call routing / roaming / SS7 / USSD-adjacent logic, used by the DHIS2/USSD
  integration paths.
- `smartai/core/middleware/audit_middleware.py` + `smartai/core/security/audit.py` — buffered request
  audit logging flushed periodically to Mongo (`audit_flusher` in `app.py`).

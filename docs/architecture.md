# Architecture

## Components

| Component | Code | Runs as |
|---|---|---|
| **API** | `smartai/app.py` (FastAPI) | `granian … smartai.app:app` on port 5000 |
| **Temporal worker** | `smartai/orchestration/` | `uv run python -m smartai.orchestration.worker` |
| **DHIS2 pipeline** | `smartai/connectors/dhis2/pipeline.py` (QuixStreams) | `uv run python -m smartai.connectors.dhis2.pipeline` |
| **Form events pipeline** | `smartai/connectors/forms/pipeline.py` (QuixStreams) | `uv run python -m smartai.connectors.forms.pipeline` |
| **HTTP connections pipeline** | `smartai/connectors/http/pipeline.py` (QuixStreams) | `uv run python -m smartai.connectors.http.pipeline` |
| **Web app** | `ui/` (React, Vite, Tailwind, TanStack Query) | Static files built with `pnpm build`: served by the API at `/ui/`, or any static host |

`bootstrap.sh` starts the first five together, as the container does.

## The API

`smartai/app.py` is the composition root: it builds the app, adds CORS, session and audit
middleware, mounts an MCP server, and includes one router per feature. Its `lifespan` connects
MongoDB, Valkey, ClickHouse, Typesense, S3 and PostgreSQL, bootstraps the Iceberg catalog,
and starts the form-event relay; the clients are attached to `app` and handed to routes by the
providers in `smartai/core/dependencies.py`.

Feature modules under `smartai/server/<feature>/` share one layout: `router.py`,
`schemas.py` (Pydantic), `models.py`, `service.py`, `dependencies.py`, `utils.py`.

## Forms

```mermaid
flowchart LR
  B["Builder<br/>ui/src/app/designer"] -- "POST/PUT /forms" --> S[FormService]
  R["Renderer<br/>ui/src/forms"] -- "GET /forms/{id}/runtime" --> S
  R -- "instances, transitions" --> S
  S --> PG[("PostgreSQL<br/>form_definitions · form_instances<br/>form_events · form_files")]
  S -- images --> S3[("S3")]
  PG -- "relay (outbox)" --> K{{"Kafka forms.events"}}
  K --> CH[("ClickHouse form_events")]
```

- **One definition document** (`FormDefinitionSpec`, `formEngine` 1.0) with four concerns:
  `data.schema` (JSON Schema — authoritative validation), `ui`, `rules`, `workflow` (+
  `permissions`). `GET /forms/spec` serves its JSON Schema.
- **Versions**: `form_key` + `version` is unique; a published version never changes, and
  each instance is pinned to the version it was filled in with.
- **Runtime projection**: `GET /forms/{id}/runtime` resolves the form for the caller — which
  version, whether they may edit, which workflow steps are open — so the client decides none
  of it.
- **Rules run on both sides**: `expressions.py`/`utils.py` on the server and
  `expressions.ts`/`rules.ts` in the browser share the conformance cases in
  `spec/expression_cases.json`. The browser validates for UX; the server recomputes
  calculated fields, drops hidden ones and validates again.
- **Organisations**: definitions and instances carry the owning Casdoor organisation;
  `utils.in_organization` and `FormService._organization_scope` enforce who sees what.
- **Events**: every change writes a `form_events` row in the same transaction (audit trail
  *and* Kafka outbox); `FormEventRelay` ships unpublished rows to Kafka.

## Connections: DHIS2 and HTTP

Both connection types are rows of the PostgreSQL `connections` registry managed from the web
app (see [Connections](connections.md)); Temporal owns the finite part, QuixStreams the
continuous part. Whatever the type, rows land in three shared ClickHouse tables
(`smartai/connectors/tables.py`): `connections` (a mirror of the registry),
`connection_metadata` and `connection_data`, with the record kept whole in a `JSON` payload;
the `dhis2_*` views and HTTP typed views read them. Form fields query a connection through
`GET /connections/{id}/lookup` (`smartai/server/connections/lookup.py`) — live, from the
ClickHouse copy, or from Typesense (`smartai/connectors/search_index.py`).

### DHIS2 connections

```mermaid
flowchart LR
  SCH["Temporal schedules<br/>dhis2-&lt;id&gt;-&lt;stream&gt;"] --> WF[Dhis2PullWorkflow]
  WF -- "fetch since watermark" --> D[DHIS2]
  WF --> RAW{{dhis2.raw.*}}
  RAW --> P["pipeline: normalise · validate · dedup"]
  P --> CLEAN{{dhis2.clean.data}} --> CH[(ClickHouse connection_data / connection_metadata)]
  P --> REJ{{dhis2.rejected.data}}
```

- `smartai/connectors/dhis2/` — `models.py` (`Dhis2ConnectionSpec` and the workflow
  inputs/outputs, sandbox-safe), `source.py` (the QuixStreams source run in a spawned process),
  `pipeline.py` and `schema.py` (normalisers into the shared tables, the `dhis2_*` views), `state.py` (read-only access
  to the watermarks of the earlier MongoDB-based ingestion, for the import).
- `smartai/orchestration/` — `Dhis2PullWorkflow` (begin run → fetch since the stream's
  watermark → finish run, advancing it) and `Dhis2BackfillWorkflow` (a period range month by
  month), one schedule per enabled stream.
- `smartai/server/connections/seed.py` — imports the `dhis2.sources` config entries as DHIS2
  connections when the worker starts.

Watermarks are kept per stream on the connection row, in the DHIS2 server's clock. Run a
stream by hand with `POST /connections/{id}/run?stream=…`, backfill with
`POST /connections/{id}/backfill`.

### HTTP connections

The generic version of the same split, for any JSON API:

- `smartai/connectors/http/` — `models.py` (`ConnectionSpec` and the workflow inputs/outputs,
  sandbox-safe), `client.py` (auth, pagination, retries), `source.py` (the QuixStreams source
  run in a spawned process, like DHIS2's), `schema.py` and `pipeline.py` (records into
  `connection_data` or `connection_metadata` as the spec's `target` says; a mapping is a view).
- `smartai/server/connections/` — the `/connections` API for both types, permissions
  (`workflow:*`), the `connections`/`connection_runs` tables (`type` tells the kinds apart,
  `usage` what they are for), `warehouse.py` (the ClickHouse mirror, views and metadata
  lookups), `lookup.py` (form lookups) and `store.py` used by the activities.
- `smartai/connectors/migrate.py` — moves the earlier per-type tables into the shared ones.
- `smartai/orchestration/` — `HttpPullWorkflow` (begin run → pull → finish run), one schedule
  `http-<id>` per connection. The schedules of both types are kept in step by the API through
  `ConnectionScheduler` and reconciled on worker start by `ensure_connection_schedules`.

Secrets are Fernet-encrypted at rest (`smartai/core/security/secrets.py`) and loaded by the
activity straight into the source process, so they never enter Temporal's history.

## The web app

| Folder | Contents |
|---|---|
| `ui/src/app/landing/` | Public landing page and map illustration. |
| `ui/src/auth/` | `/auth` client, session storage, token refresh. |
| `ui/src/app/workspace/` | Sidebar navigation, overview, inbox, submissions, form pages. |
| `ui/src/app/designer/` | Form builder; `model.ts` edits the definition document in place. |
| `ui/src/connections/`, `ui/src/app/connections/` | Connections client, hooks and editor schema; list, detail and editor pages. |
| `ui/src/forms/` | Reusable renderer library: `FormRenderer`, field registry, API client, query hooks. |

Routing is hash-based (`#/forms/…`), so the build works from any path with no server
rewrites — at `/ui/` on the API, or on GitHub Pages.

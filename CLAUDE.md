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

```bash
uv sync --frozen                 # install/sync dependencies exactly as locked
uv run pytest                    # run the test suite
uv run pytest tests/test_app.py  # run a single test file
uv run pytest tests/test_app.py::test_missing_headers  # run a single test
```

Run the app locally the same way the container does (`bootstrap.sh`): it syncs deps, starts a Celery
worker for the scheduler, then starts the FastAPI app under Granian.

```bash
./bootstrap.sh
# or individually:
uv run celery -A smartai.scheduler worker --queues=smartai --loglevel=INFO --pool=eventlet
uv run granian --interface asgi --host 0.0.0.0 --port 5000 --workers 1 smartai.app:app
```

Docker/compose helpers live in `docker/` (`docker-compose.yml` for Redis, `docker-compose-kafka.yaml` for
Kafka, `kafka-deployment.yaml` for k8s). `Dockerfile` builds the production image; CI
(`.github/workflows/docker.yaml`) builds and pushes it on pushes to `master`/`dev`, tagging with the
version read from `pyproject.toml`.

There is no configured linter/formatter (no ruff/black/mypy config) — match existing code style.

## Configuration

The app reads a single YAML config file at startup via `smartai/utils/config.py`
(`init_config`/`sync_init_config`), from the path `/opt/smartai/config.ini` (YAML despite the `.ini`
extension; overridable by passing a path). `docker/config.conf` is the reference/sample layout — it
defines `auth` (Casdoor), `broker` (Kafka), `database`, `opensearch`, `cache` (Redis/Valkey), `ai`/`ai_server`
(Ollama), `smtp_settings`, `dhis2`, and CORS `origins`. Most connection managers and `smartai/core/settings.py`
(`Settings`, a `pydantic-settings` model with `aws`/`iceberg` sub-settings) pull from this loaded config.
Missing config file raises at startup — the file must exist before the app can boot.

## Architecture

### App composition and lifecycle

`smartai/app.py` is the single FastAPI composition root: it builds the `FastAPI` app, wires
CORS/Session/Audit middleware, mounts a `FastApiMCP` server, and includes one `APIRouter` per feature
module (schemas, uischemas, metadata, alkuistore, integration, uploads, email, analytics, gateways,
lakehouse, auth/users). The `lifespan` context manager does most of the heavy startup work: bootstraps an
Iceberg REST catalog via Gravitino (`smartai/core/bootstrap_gravitino.py`), creates the observation table
if missing, connects Mongo/Redis/ClickHouse/Milvus/Typesense/S3 clients and stashes them directly on
`app.<name>_client` attributes, waits for the Celery worker to respond to a ping, and kicks off background
asyncio tasks (DHIS2 streaming flow, audit buffer flush).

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
- `smartai/database/streaming.py` / `stream_dhis2.py` — the older DHIS2-focused streaming path
  (`StreamingTaskApp` subclasses `quixstreams.Application`), used to fan DHIS2 resources into Kafka topics
  and sink them to DuckDB (`duckdb_sink.py`) or OpenSearch (`opensearch_sink.py`).

Background/async jobs run through Celery: `smartai/scheduler/celery.py` defines the `scheduler` Celery
app (broker/backend come from `smartai/database/config.py`), tasks live in `smartai/scheduler/tasks.py`,
and are queued from route handlers (e.g. `POST /tasks` in `app.py`) via `.apply_async(queue="smartai")`.

### Auth & security

Two auth layers exist side by side: Casdoor (`smartai/auth/`, `smartai/connection/api_client_manager.py`,
OAuth-style `/login` and `/callback` in `app.py`) and Keycloak (`fastapi_keycloak_middleware`, configured
but not currently attached to the app — see the commented-out `setup_keycloak_middleware` call in
`app.py`). `smartai/core/security/` implements a more involved device/proof-of-possession auth scheme
across many small single-purpose files — `device.py`, `pop.py`, `attestation.py`, `tokens.py`,
`refresh.py`, `revocation.py`, `risk.py`, `jwt.py`, `tenants.py`, `policy.py`, `geoip.py` — read `pop.py`
and `middleware_pop.py` together to understand the request-verification flow.

### Data layer

`smartai/connection/` holds one manager class per external system (Mongo, Postgres, ClickHouse, Redis/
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

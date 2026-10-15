import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
from typing import Any, AsyncGenerator, AsyncIterator, Dict
from fastapi.templating import Jinja2Templates

from smartai.auth.userModel import User
from smartai.auth.utils import get_user_from_session
from smartai.connection.mongodb_manager import MongoDBManager
from smartai.connectors.sinks.clickhouse import IcebergClickHouseSync
from smartai.connectors.sinks.lakehouse import LakehouseStreamService
from smartai.core.bootstrap_gravitino import bootstrap_gravitino
from smartai.core.dependencies import get_api_client_manager, get_cache_manager, get_clickhouse_manager, get_httpx_manager, get_mongodb_manager, get_s3_manager, get_typesense_manager, get_app_settings
from smartai.core.middleware.audit_middleware import AuditMiddleware
from smartai.core.security.audit import AuditBuffer
from smartai.core.settings import AppState, S3ObjectSettings
from smartai.server.lakehouse.schema import OBSERVATION_SCHEMA, PARTITION_SPEC
from smartai.core.state import ValkeyStateStore
from smartai.auth.mobile import MobileAuthService
from smartai.server.schemas.router import router as SchemasRouter
from smartai.server.uischemas.router import router as UiSchemasRouter
from smartai.server.metadata.router import router as MetadataRouter
from smartai.server.alkuistore.router import router as AlkuistoreRouter
from smartai.server.integration.router import router as IntegrationRouter
from smartai.server.uploads.router import router as UploadsRouter
from smartai.server.email.router import router as EmailSenderRouter
from smartai.server.analytics.router import router as AnalyticsRouter
from smartai.server.lakehouse.router import router as LakeHouseRouter
from smartai.server.gateways.router import router as GatewaysRouter
from smartai.server.tasks.router import router as TasksRouter
from smartai.server.forms.router import router as FormsRouter
from smartai.server.connections.router import router as ConnectionsRouter
from smartai.server.bi.router import router as BiRouter, sso_router as BiSsoRouter
from smartai.server.site.router import router as SiteRouter
from smartai.server.connections import models as _connection_tables  # noqa: F401  (created by init_db)
from smartai.server.forms.events import FormEventPublisher, FormEventRelay
from smartai.server.forms.models import upgrade_form_tables
from smartai.server.connections.models import rename_legacy_connection_tables, upgrade_connection_tables
from smartai.connection.postgres_manager import PostgreSQLManager
from smartai.auth.router import router as UsersRouter
from smartai.auth.admin.router import router as UserAdminRouter

from smartai.auth.config import Config

from beanie.exceptions import CollectionWasNotInitialized
from fastapi import FastAPI, Depends, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from starlette.middleware.sessions import SessionMiddleware

from fastapi_mcp import FastApiMCP
from pyiceberg.exceptions import NoSuchTableError
import boto3
#from observability import instrument_app


configuration = get_app_settings()

# Authentication Settings
auth = configuration.auth
auth_type="KEYCLOAK"

excluded_routes = [
    "/stream",
    "/video"
]

origins = configuration.origins

app_name = auth.application_name
auth_server = auth.server

# Store our connection managers in app state
#app_state: Dict[str, Any] = {}
mongo_client = get_mongodb_manager()

audit_buffer = AuditBuffer()


async def audit_flusher(mongo):
    while True:
        await asyncio.sleep(audit_buffer.flush_interval)
        await audit_buffer.flush(mongo)


def _ensure_table_exists(app_state: AppState) -> bool:
    """Create the Bronze Iceberg table if it doesn't exist yet."""
    settings = get_app_settings()
    namespace = settings.iceberg.namespace
    try:
        app_state.catalog.load_table(app_state.table_identifier)
        return True
    except NoSuchTableError:
        app_state.catalog.create_namespace_if_not_exists(namespace)
        app_state.catalog.create_table(
            identifier=app_state.table_identifier,
            schema=OBSERVATION_SCHEMA,
            partition_spec=PARTITION_SPEC,
            location=f"{settings.iceberg.warehouse.rstrip('/')}/{namespace}/{settings.iceberg.table}",
        )
        return False


@asynccontextmanager
async def lifespan(app: FastAPI)->AsyncGenerator[Dict[str, Any]]:
        app.httpx_client = get_httpx_manager()
        
        """Initialise catalog and S3 client once at startup."""
        # Iceberg REST catalog
        app_state = AppState()
        settings = get_app_settings()

        # A wrong aws.region makes AWS S3 answer every catalog write with a 301,
        # so resolve the warehouse bucket's real region before anything uses it.
        try:
            await asyncio.to_thread(settings.align_s3_region)
        except Exception as exc:
            print(f"Could not verify S3 bucket region: {exc}")

        # Gravitino owns the metalake/catalog and serves the Iceberg REST endpoint.
        await bootstrap_gravitino(settings)

        print("Loading Catalog Services")
        try:
            app_state.catalog = settings.load_iceberg_catalog()
            app_state.table_identifier = settings.iceberg.table_identifier

            _ensure_table_exists(app_state=app_state)

            # AWS S3
            app_state.s3 = boto3.client("s3", **settings.aws.boto3_kwargs())
            app_state.s3_settings = S3ObjectSettings(
                bucket_name=settings.aws.s3_bucket_name,
                image_prefix=settings.aws.s3_image_prefix,
            )
        except Exception as exc:
            print(f"Check lakehouse settings: {exc}")
        sdk_config = Config()
        print(f"Loading Caching Services")
        await sdk_config.get_auth_config()
        # MongoDB is optional (`database:` section): schema modules, uploads and the
        # request audit log use it. Without it (or while it is down at boot) those
        # routes answer 503 and the audit log is not written.
        app.db_client = None
        if MongoDBManager.configured():
            try:
                await mongo_client.connect()
                app.db_client = mongo_client
            except Exception as exc:
                print(f"MongoDB not connected (its routes answer 503): {exc}")
        else:
            print("MongoDB not configured (no `database:` section); its routes answer 503")
        # Milvus (optional `vector` extra) is connected on first use: get_milvus_client.
        app.milvus_client = None
        app.auth_config = sdk_config
        
        app.clickhouse_client = get_clickhouse_manager()
        app.api_client = get_api_client_manager()
        app.ts_client = get_typesense_manager()
        app.cache_client = await get_cache_manager()
        app.settings = app_state
        app.s3_client = get_s3_manager(settings=settings)
        await app.s3_client.ensure_bucket()

        # Streaming ingest: FastAPI -> FastAPISource -> Kafka -> Iceberg on S3.
        # QuixStreams' Application.run() installs signal handlers, so the pipeline
        # owns its own process and receives records over a shared queue.
        app.lakehouse_stream = LakehouseStreamService(settings=settings)
        try:
            app.lakehouse_stream.start()
        except Exception as exc:
            print(f"Lakehouse streaming pipeline not started: {exc}")

        # Serving layer for GET /observations/v1/stream: ClickHouse reads the
        # Iceberg files on S3 and materialises them into its own sink table. It
        # connects lazily, so a ClickHouse that is still starting doesn't block boot.
        app.iceberg_clickhouse_sync = IcebergClickHouseSync(settings=settings)

        # Idempotency keys, seq, upload sessions and review decisions for the
        # mobile sync endpoints (Valkey; connects lazily).
        app.observation_state = ValkeyStateStore.from_config()

        # Mobile sign-in: Casdoor checks credentials, this API issues the tokens
        # and keeps the sessions (Valkey) so they can be refreshed and revoked.
        app.mobile_auth = MobileAuthService.from_settings(
            settings.auth, ValkeyStateStore.from_config(prefix="smartai:auth:")
        )
        try:
            # Fetch the Casdoor signing cert now, so a misconfiguration shows at boot.
            await app.mobile_auth.ensure_keys()
        except Exception as exc:
            print(f"Mobile auth signing key not loaded yet (retried on demand): {exc}")

        # Forms (definitions, instances, workflow events), connections (HTTP, DHIS2) and the
        # BI dashboard registry live in PostgreSQL. The
        # engine connects lazily; a database that is not up yet fails the
        # requests that need it, not the boot.
        app.pg_client = PostgreSQLManager(settings.postgres)
        try:
            await app.pg_client.init_db(
                upgrade_form_tables, upgrade_connection_tables, prepare=(rename_legacy_connection_tables,)
            )
        except Exception as exc:
            print(f"Forms database not initialised (form routes will fail until it is): {exc}")
        # Ships form events from PostgreSQL to Kafka, retrying while Kafka is down.
        app.form_event_publisher = FormEventPublisher(settings)
        app.form_event_relay = FormEventRelay(
            app.pg_client, app.form_event_publisher, interval=settings.forms.relay_interval
        )
        form_events_task = (
            asyncio.create_task(app.form_event_relay.run()) if settings.forms.publish_events else None
        )

        # DHIS2 and HTTP pull connections are scheduled by Temporal and
        # run by its own worker (smartai.orchestration.worker); nothing to start here.
        audit_task = asyncio.create_task(mongo_client.audit_background_task()) if app.db_client is not None else None
        #worker_task = asyncio.create_task(start_workers(mongo=mongo_client))
        
        yield
        if audit_task is not None:
            audit_task.cancel()
        if form_events_task is not None:
            form_events_task.cancel()
        try:
            await asyncio.to_thread(app.form_event_publisher.close)
            await app.pg_client.close()
        except Exception as exc:
            print(f"Forms shutdown: {exc}")
        #worker_task.cancel()
        ## Shutdown and close connections
        app.lakehouse_stream.stop()
        try:
            await app.iceberg_clickhouse_sync.close()
        except Exception as exc:
            print(f"ClickHouse sync shutdown: {exc}")
        try:
            await app.mobile_auth.close()
            await app.mobile_auth.state.close()
        except Exception as exc:
            print(f"Mobile auth shutdown: {exc}")
        try:
            await app.observation_state.close()
        except Exception as exc:
            print(f"Observation state shutdown: {exc}")
        await mongo_client.close()  # a no-op when it never connected

app = FastAPI(
    title="Bombeke Observation Platform",
    description="Bombeke Lakehouse",
    version="1.0.0",
    lifespan=lifespan
)
# app.mount("/web", StaticFiles(directory="./web/dist", html=True), name="web")
templates = Jinja2Templates(directory="smartai/templates")


app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"]
)

app.add_middleware(
    SessionMiddleware,
    secret_key=os.urandom(24),
    session_cookie="fastapi-session",
    max_age = 86400
)

app.add_middleware(AuditMiddleware)

app.include_router(UsersRouter)
app.include_router(UserAdminRouter)
app.include_router(SchemasRouter)
app.include_router(UiSchemasRouter)
app.include_router(MetadataRouter)
app.include_router(AlkuistoreRouter)
app.include_router(IntegrationRouter)
app.include_router(UploadsRouter)
app.include_router(EmailSenderRouter)
app.include_router(AnalyticsRouter)
app.include_router(GatewaysRouter)
app.include_router(LakeHouseRouter)
app.include_router(TasksRouter)
app.include_router(FormsRouter)
app.include_router(ConnectionsRouter)
app.include_router(BiRouter)
app.include_router(BiSsoRouter)
app.include_router(SiteRouter)
#app.router.redirect_slashes = False

# Web app (`cd ui && pnpm build`), served at /ui/ when the build exists.
UI_DIST = Path(os.environ.get("SMARTAI_UI_DIR", Path(__file__).resolve().parent.parent / "ui" / "dist"))
UI_SERVED = (UI_DIST / "index.html").is_file()
if UI_SERVED:
    app.mount("/ui", StaticFiles(directory=UI_DIST, html=True), name="ui")
else:
    print(f"UI build not found at {UI_DIST}; /ui is not served")

mcp = FastApiMCP(app)
mcp.mount_http(AnalyticsRouter)

#instrument_app(app)
# Keycloak (not attached; needs the `keycloak` extra):
"""from fastapi_keycloak_middleware import KeycloakConfiguration, setup_keycloak_middleware
setup_keycloak_middleware(
    app,
    keycloak_configuration=KeycloakConfiguration(
        url=auth.server,
        realm=auth.real_name,
        client_id=auth.client_id,
        client_secret=auth.client_secret,
    ),
    exclude_patterns=excluded_routes
)"""


# Start Routines

@app.get("/", include_in_schema=False)
async def index():
    # The web app is the default page when its build is served.
    if UI_SERVED:
        return RedirectResponse(url="/ui/")
    return {"data": []}

@app.get("/dashboard")
async def dashboard_route(currentUser: User = Depends(get_user_from_session)):

    return {"message": "Welcome!", "user": currentUser}

        
async def _mongo_state(request: Request) -> str:
    """`up`, `down`, or `off` (not configured) — MongoDB is optional, so it never fails a probe."""
    mongo: MongoDBManager | None = getattr(request.app, "db_client", None)
    if mongo is None:
        return "off" if not MongoDBManager.configured() else "down"
    return "up" if await mongo.get_health() else "down"


@app.get("/health")
async def health(request: Request):
    return {"status": "ok", "mongodb": await _mongo_state(request)}

@app.get("/ready")
async def ready(request: Request):
    return {"ready": True, "mongodb": await _mongo_state(request)}


@app.exception_handler(CollectionWasNotInitialized)
async def mongo_not_initialised(request: Request, exc: CollectionWasNotInitialized):
    # A Beanie document used while MongoDB is off (not configured, or down at boot).
    return JSONResponse(status_code=503, content={"detail": "MongoDB is not available."})


def main() -> None:
    from granian import Granian

    Granian(
        target="smartai.smartai.app:app",
        interface="asgi",
        address="0.0.0.0",
        port=5000,
        workers=4,
    ).serve()
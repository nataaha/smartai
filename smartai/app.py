import asyncio
from contextlib import asynccontextmanager
import os
import time
from typing import Annotated, Any, AsyncIterator, Dict
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from smartai.auth.userModel import User
from smartai.auth.utils import get_user_from_session
from smartai.connection.mongodb_manager import MongoDBManager
from smartai.connectors.sinks.clickhouse import IcebergClickHouseSync
from smartai.connectors.sinks.lakehouse import LakehouseStreamService
from smartai.core.bootstrap_gravitino import bootstrap_gravitino
from smartai.core.dependencies import get_api_client_manager, get_auth_config, get_cache_manager, get_clickhouse_manager, get_httpx_manager, get_milvus_manager, get_mongo_client, get_mongodb_manager, get_s3_manager, get_typesense_manager, get_app_settings
from smartai.core.middleware.audit_middleware import AuditMiddleware
from smartai.core.security.audit import AuditBuffer
from smartai.core.settings import AppState, S3ObjectSettings
from smartai.database.redis import RedisConnection
from smartai.database.stream_dhis2 import run_flow_main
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
from smartai.auth.router import router as UsersRouter

from smartai.auth.config import Config
from smartai.utils.query import AuthApiRequest, ByodAiPromptRequest
from smartai.utils.config import sync_init_config

from fastapi import FastAPI, Depends, HTTPException, Request, Body, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi_keycloak_middleware import KeycloakConfiguration

from starlette.middleware.sessions import SessionMiddleware

from smartai.scheduler.celery import scheduler
from fastapi_mcp import FastApiMCP
from pyiceberg.exceptions import NoSuchTableError
import boto3
#from observability import instrument_app


configuration = sync_init_config()

# Authentication Settings
auth = configuration.get('auth')
auth_type="KEYCLOAK"

excluded_routes = [
    "/stream",
    "/video"
]
# Set up Keycloak
keycloak_config = KeycloakConfiguration(
    url=auth['server'],
    realm=auth['real_name'],
    client_id=auth['client_id'],
    client_secret=auth['client_secret'],
)

origins = configuration.get('origins',[])

app_name = auth['application_name']
auth_server = auth['server']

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
async def lifespan(app: FastAPI)->AsyncIterator[Dict[str, Any]]:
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
        redis_conn = RedisConnection()
        await sdk_config.get_auth_config()
        #app.db_client = await init_mongodb(app=app)
        await mongo_client.connect()
        app.db_client = mongo_client
        app.milvus_client = get_milvus_manager()
        app.auth_config = sdk_config
        
        app.clickhouse_client = get_clickhouse_manager()
        app.redis_client = await redis_conn.get_conn()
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

        # Run scheduler tasks
        while True:
            try:
                # Attempt to ping the Celery worker (simple check)
                scheduler.control.ping()
                break
            except Exception:
                print("Waiting for Celery worker to be ready...")
                time.sleep(2)  # Retry every 2 seconds
        
        
        tasks = [
            asyncio.create_task(run_flow_main()),
        ]  
        audit_task = asyncio.create_task(mongo_client.audit_background_task())
        #worker_task = asyncio.create_task(start_workers(mongo=mongo_client))
        
        yield
        audit_task.cancel()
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
        await mongo_client.close()
        for task in tasks:
            task.cancel()
        try:
            await task  # Ensure proper cleanup
        except asyncio.CancelledError:
            print("Task cancelled successfully.")
                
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
#app.router.redirect_slashes = False

mcp = FastApiMCP(app)
mcp.mount_http(AnalyticsRouter)

#instrument_app(app)
# Add middleware with basic config
"""setup_keycloak_middleware(
    app,
    keycloak_configuration=keycloak_config,
    exclude_patterns=excluded_routes
)"""


# Start Routines

@app.get("/")
async def index():
    return { 
        "data": []
    }

@app.post("/tasks")
def get_tasks():
    from smartai.scheduler.tasks import run_pipeline_http_opensearch, run_pipeline_duckdb
    task2 = run_pipeline_http_opensearch.apply_async(kwargs={'verify_certs': False},queue="smartai")
    task = run_pipeline_duckdb.apply_async(queue="smartai")
    return {"task_id": task.id, "task2": task2.id }

@app.get("/tasks/{task_id}")
async def get_task_status(task_id: str):
    # Check the task status from Celery
    from celery.result import AsyncResult
    result = AsyncResult(task_id, app=scheduler)
    return {"task_id": task_id, "status": result.status}

@app.get("/dashboard")
async def dashboard_route(currentUser: User = Depends(get_user_from_session)):

    return {"message": "Welcome!", "user": currentUser}

@app.get("/login")
async def login(redirect_uri : str | None = Query(None), auth = Depends(get_auth_config)) -> RedirectResponse:
    if redirect_uri:
        auth.redirect_uri = redirect_uri
    login_url = await auth.sdk.get_auth_link(redirect_uri=auth.redirect_uri)
    return RedirectResponse(url=login_url)

@app.post("/callback", response_class=JSONResponse)
async def post_sign_in( request: Request, params: AuthApiRequest,auth = Depends(get_auth_config)) -> JSONResponse:
    code_req: str =  params.code
    state_req: str = params.state
    
    token = await auth.sdk.get_oauth_token(code_req)
    access_token = token.get("access_token")
    if isinstance(access_token, bytes):
        user = auth.sdk.parse_jwt_token(access_token)
        if not user:
            return { "status_code": 401, "detail": "Invalid token"}
        request.session["casdoorUser"] = user
    response = JSONResponse(content={ "status":"ok", "token": token })
    response.set_cookie(key="fastapi-session", value=access_token)
    return response

async def to_login_url(auth = Depends(get_auth_config)):
    redirect_url = await auth.sdk.get_auth_link(redirect_uri=auth.redirect_uri)
    return { 
        'login_url': redirect_url
    }



@app.get("/toLogin", response_class=JSONResponse)
async def to_login( data: dict = Depends(to_login_url)): 
    return data




@app.post("/byodai/ask")
async def ask(req: Annotated[ByodAiPromptRequest,Body()]=None):
    from ollama import AsyncClient
    ai_config = configuration.get('ai_server') 
    if ai_config is None:
        raise HTTPException(status_code=500, detail="AI server configuration not found")
    ai_server_host = ai_config.get('host') or 'http://localhost:11434'
    return await AsyncClient(
        host = ai_server_host
    ).generate(model='hermes3:8b', prompt=f"{req.prompt}. Respond using JSON", format='json')
        
@app.get("/health")
async def health(mongo: MongoDBManager = Depends(get_mongo_client)):
    return {"status": "ok" if await mongo.health() else "down"}

@app.get("/ready")
async def ready(mongo: MongoDBManager = Depends(get_mongo_client)):
    return {"ready": await mongo.readiness()}


def main() -> None:
    from granian import Granian

    Granian(
        target="smartai.smartai.app:app",
        interface="asgi",
        address="0.0.0.0",
        port=5000,
        workers=4,
    ).serve()
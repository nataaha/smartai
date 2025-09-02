import asyncio
from contextlib import asynccontextmanager
import os
import time
from typing import Annotated, Any, AsyncIterator, Dict
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from smartai.auth.userModel import User, UserResponse
from smartai.auth.utils import get_current_user, get_user_from_session
from smartai.core.dependencies import get_api_client_manager, get_auth_config, get_cache_manager, get_clickhouse_manager, get_httpx_manager, get_typesense_manager
from smartai.database.config import  init_mongodb, init_vector_db
from smartai.database.redis import RedisConnection
from smartai.database.stream_dhis2 import run_flow_main
from smartai.server.schemas.router import router as SchemasRouter
from smartai.server.uischemas.router import router as UiSchemasRouter
from smartai.server.metadata.router import router as MetadataRouter
from smartai.server.alkuistore.router import router as AlkuistoreRouter
from smartai.server.integration.router import router as IntegrationRouter
from smartai.server.uploads.router import router as UploadsRouter
from smartai.server.email.router import router as EmailSenderRouter
from smartai.server.analytics.router import router as AnalyticsRouter
from smartai.server.gateways.router import router as GatewaysRouter
from smartai.auth.router import router as UsersRouter

from smartai.auth.config import Config
from smartai.utils.query import AppQueryRequest, AuthApiRequest, ByodAiPromptRequest
from smartai.utils.config import sync_init_config

from fastapi import FastAPI, Depends, Query, HTTPException, Request, Body
from fastapi.middleware.cors import CORSMiddleware
from fastapi_keycloak_middleware import KeycloakConfiguration

from starlette.middleware.sessions import SessionMiddleware

from smartai.scheduler.celery import scheduler
from fastapi_mcp import FastApiMCP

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
app_state: Dict[str, Any] = {}
      
@asynccontextmanager
async def lifespan(app: FastAPI)->AsyncIterator[Dict[str, Any]]:
        sdk_config = Config()
        redis_conn = RedisConnection()
        await sdk_config.get_auth_config()
        app.db_client = await init_mongodb(app=app)
        vector_db = await init_vector_db()
        app.milvus_client = vector_db.get('client')
        app.auth_config = sdk_config
        app.httpx_client = get_httpx_manager()
        app.clickhouse_client = get_clickhouse_manager()
        app.redis_client = await redis_conn.get_conn()
        app.api_client = get_api_client_manager()
        app.ts_client = get_typesense_manager()
        app.cache_client = await get_cache_manager()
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
 
        yield 

        ## Shutdown and close connections 
        for task in tasks:
            task.cancel()
        try:
            await task  # Ensure proper cleanup
        except asyncio.CancelledError:
            print("Task cancelled successfully.")
                
app = FastAPI(lifespan=lifespan)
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
#app.router.redirect_slashes = False

mcp = FastApiMCP(app)
mcp.mount_http(AnalyticsRouter)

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
async def login(auth = Depends(get_auth_config)) -> RedirectResponse:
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

@app.post("/auth/logout", response_class=JSONResponse)
async def post_sign_out(request: Request, data: dict = Depends(to_login_url)) -> dict[str, str]:
    if request.session.get("casdoorUser") is not None:
        del request.session["casdoorUser"]
    return data

@app.get("/toLogin", response_class=JSONResponse)
async def to_login( data: dict = Depends(to_login_url)): 
    return data

@app.get("/auth/register", response_class=JSONResponse)
async def register(auth = Depends(get_auth_config)):
    return { 
        'register_url': f"{auth.server}/signup/{auth.app_name}"
    }
@app.get("/auth/forgot", response_class=JSONResponse)
async def forgot(auth = Depends(get_auth_config)):
    return { 
        'forgot_url': f"{auth.server}/forget/{auth.app_name}"
    }
      
      
@app.get("/auth/account", response_model=UserResponse)
async def get_account(params: Annotated[AppQueryRequest, Query()], user: User = Depends(get_current_user)) -> Dict[str, Any]:
    """
    Retrieve account information for the authenticated user.

    Args:
        params (AppQueryRequest): Query parameters for the request.
        user (User): The authenticated user object.

    Returns:
        Dict[str, Any]: A dictionary containing the status and user data.
    """
    return user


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
        

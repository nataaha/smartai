from typing import TYPE_CHECKING, Annotated, Any, Optional

from fastapi import Depends, HTTPException, Request, status
from casdoor import AsyncCasdoorSDK


from smartai.connection.api_client_manager import ApiClient
from smartai.connection.cache_manager import ValkeyManager
from smartai.connection.dhis2_httpx_manager import DHIS2ClientManager
from smartai.connection.drupal.drupal_manager import DrupalManager
from smartai.connection.email_manager import EmailSender
from smartai.connection.clickhouse_manager import ClickhouseManager
from smartai.connection.httpx_manager import HTTPXManager
from smartai.connection.mongodb_manager import MongoDBManager
from smartai.connection.postgres_manager import PostgreSQLManager
from smartai.connection.typesense_manager import TypesenseManager
from smartai.connectors.sinks.clickhouse import IcebergClickHouseSync
from smartai.connectors.sinks.lakehouse import LakehouseStreamService
from smartai.connectors.sources.producer import RecordProducer
from smartai.core.settings import AppState, Settings, get_base_settings
from smartai.core.state import StateStore, ValkeyStateStore
from smartai.auth.mobile import AuthError, MobileAuthService
from smartai.connection.storage_manager import AWSS3Manager
from smartai.utils.optional import MissingExtraError, require

if TYPE_CHECKING:  # optional extras: imported only when their routes are used
    from smartai.core.nlp.nlp_query_agent import LocalLLMDatabaseAgent
    from smartai.core.nlp.nlp_query_manager import NLPQueryManager
    from smartai.database.vector import MilvusVectorHandler


def _unavailable(exc: MissingExtraError) -> HTTPException:
    return HTTPException(status_code=503, detail=str(exc))

def get_typesense_manager(**kwargs) -> TypesenseManager:
    return TypesenseManager(**kwargs)

def get_dhis2_client_manager() -> DHIS2ClientManager:
    return DHIS2ClientManager()

def get_clickhouse_manager(db_name: str = 'dhis2'):
    return ClickhouseManager(database=db_name)

def get_email_sender(profile: str = "default"):
    return EmailSender(profile=profile)

def get_httpx_manager(**kwargs):
    return HTTPXManager(**kwargs)

def get_api_client_manager() -> ApiClient:
    return ApiClient()

def get_milvus_manager() -> "MilvusVectorHandler":
    """A new Milvus handler; needs the `vector` extra."""
    for module in ("pymilvus", "docarray"):
        require(module, "vector")
    from smartai.database.vector import MilvusVectorHandler

    return MilvusVectorHandler()

def get_nlp_query_manager() -> "NLPQueryManager":
    """Needs the `nlp` extra (`nlp-local` for the local transformers model)."""
    try:
        for module in ("ollama", "openai"):
            require(module, "nlp")
        from smartai.core.nlp.nlp_query_manager import NLPQueryManager
    except MissingExtraError as exc:
        raise _unavailable(exc) from exc
    return NLPQueryManager()

def get_nlp_query_agent_manager() -> "LocalLLMDatabaseAgent":
    """Needs the `nlp` extra."""
    try:
        for module in ("langchain_core", "langchain_ollama"):
            require(module, "nlp")
        from smartai.core.nlp.nlp_query_agent import LocalLLMDatabaseAgent
    except MissingExtraError as exc:
        raise _unavailable(exc) from exc
    return LocalLLMDatabaseAgent()

def get_drupal_manager():
    return DrupalManager()

async def get_cache_manager() -> ValkeyManager:
    return ValkeyManager()

def get_mongodb_manager() -> MongoDBManager:
    return MongoDBManager()

def get_s3_manager(settings: Settings) -> AWSS3Manager:
    return AWSS3Manager(settings=settings)

def get_cache_client(request: Request) -> ValkeyManager:
    return request.app.cache_client

def get_s3_client(request: Request) -> AWSS3Manager:
    return request.app.s3_client

async def get_mongo_client(request: Request) -> MongoDBManager:
    """The MongoDB connection made at startup; 503 when MongoDB is not configured or not reachable."""
    client = getattr(request.app, "db_client", None)
    if client is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="MongoDB is not available.")
    return client

def get_pg_client(request: Request) -> PostgreSQLManager:
    return request.app.pg_client

async def get_httpx_client(request: Request) -> HTTPXManager:
    return request.app.httpx_client

async def get_cache(request: Request) : #-> AsyncCacheClient:
    return request.app.cache_client

async def get_auth_config(request: Request) -> AsyncCasdoorSDK:
    return request.app.auth_config

async def get_api_client(request: Request) -> ApiClient:
    return request.app.api_client

async def get_milvus_client(request: Request) -> Any:
    """The shared Milvus handler, created on first use (503 without the `vector` extra)."""
    client = getattr(request.app, "milvus_client", None)
    if client is None:
        try:
            client = get_milvus_manager()
        except MissingExtraError as exc:
            raise _unavailable(exc) from exc
        request.app.milvus_client = client
    return client

async def get_ts_client(request: Request) -> TypesenseManager:
    return request.app.ts_client

def get_settings(request: Request) -> AppState:
    """Startup-created lakehouse singletons (Iceberg catalog, S3 client)."""
    return request.app.settings

def get_app_settings() -> Settings:
    """The process-wide settings — the same instance the pipelines and workers use."""
    return get_base_settings()

def get_producer(request: Request) -> RecordProducer:
    return request.app.producer

def get_lakehouse_stream(request: Request) -> Optional[LakehouseStreamService]:
    """The running QuixStreams ingest pipeline, or None when it failed to start."""
    return getattr(request.app, "lakehouse_stream", None)

def get_iceberg_clickhouse_sync(request: Request) -> IcebergClickHouseSync:
    """Iceberg -> ClickHouse materialisation + query service (see `lifespan`)."""
    sync = getattr(request.app, "iceberg_clickhouse_sync", None)
    if sync is None:
        # The startup hook could not build it (no ClickHouse config); build one
        # lazily so the route can report the real failure instead of a 500.
        sync = IcebergClickHouseSync(settings=get_app_settings())
        request.app.iceberg_clickhouse_sync = sync
    return sync

def get_observation_state(request: Request) -> StateStore:
    """Valkey-backed bookkeeping for the mobile sync endpoints (see `lifespan`)."""
    state = getattr(request.app, "observation_state", None)
    if state is None:
        state = ValkeyStateStore.from_config()
        request.app.observation_state = state
    return state


async def get_mobile_auth(request: Request) -> MobileAuthService:
    """Token issuing/verification for the mobile app (see `lifespan`).

    Also re-reads the Casdoor signing cert when due. A failure there is not
    raised here: routes that only see Casdoor (web) tokens must keep working, and
    the mobile routes answer 503 when they actually need the key.
    """
    service = getattr(request.app, "mobile_auth", None)
    if service is None:
        # Read only when the service is built, honouring `dependency_overrides` (tests).
        settings = request.app.dependency_overrides.get(get_app_settings, get_app_settings)()
        service = MobileAuthService.from_settings(
            settings.auth, ValkeyStateStore.from_config(prefix="smartai:auth:")
        )
        request.app.mobile_auth = service
    try:
        await service.ensure_keys()
    except AuthError:
        pass  # logged by ensure_keys
    return service


S3Depends = Annotated[AWSS3Manager, Depends(get_s3_client)]
CacheDepends = Annotated[ValkeyManager, Depends(get_cache_client)]
AppStateDepends = Annotated[AppState, Depends(get_settings)]
SettingsDepends = Annotated[Settings, Depends(get_app_settings)]
LakehouseStreamDepends = Annotated[
    Optional[LakehouseStreamService], Depends(get_lakehouse_stream)
]
IcebergClickHouseDepends = Annotated[
    IcebergClickHouseSync, Depends(get_iceberg_clickhouse_sync)
]
ObservationStateDepends = Annotated[StateStore, Depends(get_observation_state)]
MobileAuthDepends = Annotated[MobileAuthService, Depends(get_mobile_auth)]

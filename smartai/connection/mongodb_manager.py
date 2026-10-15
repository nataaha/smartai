from contextlib import asynccontextmanager
from typing import Optional, Dict, Any, AsyncIterator, Type, TypeVar, Deque
from collections import deque
import asyncio

from pydantic import BaseModel, ConfigDict
from fastapi import UploadFile

from pymongo import AsyncMongoClient 
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.asynchronous.client_session import AsyncClientSession
from gridfs import AsyncGridFSBucket


from beanie import init_beanie

from smartai.auth.userModel import User
from smartai.core.models.security_models import (
    AuditLog,
    Device,
    OAuthState,
    RefreshToken,
    RevokedToken,
    RevokedUser,
)
from smartai.core.schemas import ApiAuditLog, OutboxEvent
from smartai.core.utils.helpers import is_pydantic_object_id
from smartai.server.alkuistore.schemas import AlkuistoreModel
from smartai.server.email.schemas import EmailModel
from smartai.server.gateways.schemas import UssdModel
from smartai.server.metadata.schemas import MetadataModel
from smartai.server.uischemas.schemas import UiSchemasModel
from smartai.server.uploads.schemas import UploadModel
from smartai.server.schemas.schemas import SchemasModel
from smartai.core.settings import get_base_settings

T = TypeVar("T")
D = TypeVar("D")


ALL_BEANIE_MODELS = [
    SchemasModel,
    UiSchemasModel,
    MetadataModel,
    AlkuistoreModel,
    UploadModel,
    EmailModel,
    UssdModel,
    Device,
    RefreshToken,
    AuditLog,
    OAuthState,
    RevokedUser,
    RevokedToken,
    ApiAuditLog,
    OutboxEvent
]


class MongoDBManager(BaseModel):
    """
    Application-level MongoDB manager.
    Lifecycle controlled by FastAPI lifespan.

    Usage:
        async with mongo.transaction() as session:
        await MyModel.insert(doc, session=session)
        await OtherModel.find_one(...).update(
            {"$set": {...}},
            session=session,
        )

    """

    db_name: str = "alkuiserver"
    enable_encryption: bool = False
    client: Optional[AsyncMongoClient] = None
    database: Optional[AsyncDatabase] = None
    read_database: Optional[AsyncDatabase] = None

    write_client: AsyncMongoClient | None = None
    read_client: AsyncMongoClient | None = None

    audit_queue: Deque[dict] = deque(maxlen=1000)
    audit_flush_interval: int = 2  # seconds

    model_config = ConfigDict(
        arbitrary_types_allowed=True,
        extra="ignore",
    )

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------

    @staticmethod
    def configured() -> bool:
        """Whether the config has a `database:` section (MongoDB is optional)."""
        return get_base_settings().database is not None

    @property
    def connected(self) -> bool:
        return self.database is not None

    def _load_config(self) -> Dict[str, Any]:
        cfg = get_base_settings().database
        if cfg is None:
            raise RuntimeError("MongoDB is not configured (no `database:` section)")
        self.enable_encryption = cfg.encryption
        self.db_name = cfg.db_name
        # Authenticate only when a user is configured; otherwise connect
        # without credentials (and without an authSource).
        auth: Dict[str, Any] = {}
        if cfg.user:
            auth["username"] = cfg.user
            auth["password"] = cfg.password
            if cfg.auth_source:
                auth["authSource"] = cfg.auth_source
        return {
            "host": cfg.url,
            "port": cfg.port,
            **auth,
            **(cfg.options if cfg.options is not None else {
                "w":"majority",
                #"readPreference": "nearest",
                "serverSelectionTimeoutMS": 5000,
                "heartbeatFrequencyMS": 10000
            }),
        }

    # ------------------------------------------------------------------
    # Connection lifecycle
    # ------------------------------------------------------------------

    async def connect(self) -> None:
        """
        Create Mongo client and initialize Beanie.
        Must be called ONCE during app startup.
        """
        if self.client:
            return  # idempotent

        cfg = self._load_config()

        self.client = AsyncMongoClient(**cfg)
        self.write_client = AsyncMongoClient(
            **cfg,
            readPreference="primary",
        )

        self.read_client = AsyncMongoClient(
            **cfg,
            readPreference="nearest",
        )

        #self.database = self.write_client[self.db_name]
        self.read_database = self.read_client[self.db_name]
        self.database = self.client[self.db_name]

        # Initialize Beanie exactly once
        await init_beanie(
            database=self.database,
            document_models=ALL_BEANIE_MODELS,
        )

        # Health check
        try:
            ping = await self.database.command("ping")
            if ping.get("ok") != 1:
                raise RuntimeError("MongoDB ping failed")
        except Exception:
            # Leave no half-open clients behind: callers treat `connected` as the truth.
            await self.close()
            raise

        print("✅ MongoDB + Beanie initialized (PyMongo async)")

    async def close(self) -> None:
        """
        Gracefully close Mongo connection.
        """
        if self.client:
            await self.client.close()
            self.client = None
            self.database = None

        if self.read_client:
            await self.read_client.close()
            self.read_client = None
            self.read_database = None

        if self.write_client:
            await self.write_client.close()
            self.write_client = None

    # ------------------------------------------------------------------
    # Optional lifespan helper
    # ------------------------------------------------------------------

    @asynccontextmanager
    async def lifespan(self) -> AsyncIterator["MongoDBManager"]:
        """
        Optional helper if you prefer to delegate lifespan handling
        to the manager itself.
        """
        await self.connect()
        try:
            yield self
        finally:
            await self.close()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncClientSession]:
        """
        MongoDB async transaction context.
        """
        if not self.client:
            raise RuntimeError("MongoDB not initialized")

        async with await self.client.start_session() as session:
            async with session.start_transaction():
                try:
                    yield session
                except Exception:
                    await session.abort_transaction()
                    raise
                else:
                    await session.commit_transaction()

    # ------------------------------------------------------------------
    # Utilities
    # ------------------------------------------------------------------

    def get_gridfs_client(self) -> AsyncGridFSBucket:
        if self.database is None:
            raise RuntimeError("MongoDB not initialized")
        return AsyncGridFSBucket(self.database)

    async def get_health(self) -> bool:
        try:
            if self.database is None:
                return False
            res = await self.database.command("ping")
            return res.get("ok") == 1
        except Exception:
            return False

    async def get_readiness(self) -> bool:
        if not await self.get_health():
            return False
        if not await self.validate_encryption() and self.enable_encryption:
            return False
        return True

    async def validate_encryption(self) -> bool:
        res = await self.database.command("getCmdLineOpts")
        parsed = res.get("parsed", {})
        security = parsed.get("security", {})
        return security.get("enableEncryption", False)

    async def watch_collection(
        self,
        collection_name: str,
        pipeline: list | None = None,
        full_document: str = "updateLookup",
    ) -> AsyncIterator[dict]:
        """
        Async MongoDB change stream watcher.
        Requires replica set.
        Usage:
            async def watch_uploads(mongo: MongoDBManager):
                async for change in mongo.watch_collection("uploads"):
                    print("Change detected:", change)

        """
        if self.database is None:
            raise RuntimeError("MongoDB not initialized")

        collection = self.database[collection_name]

        async with collection.watch(
            pipeline=pipeline or [],
            full_document=full_document,
        ) as stream:
            async for change in stream:
                yield change
    # ------------------------------
    # Audit helpers
    # ------------------------------
    async def audit_add(self, record: dict):
        self.audit_queue.append(record)

    async def audit_flush(self):
        if not self.audit_queue or self.database is None:
            return
        batch = list(self.audit_queue)
        self.audit_queue.clear()
        await self.database["api_audit_logs"].insert_many(batch)

    async def audit_background_task(self):
        while True:
            await asyncio.sleep(self.audit_flush_interval)
            await self.audit_flush()
    
    async def upload_file(
        self,
        file: UploadFile | None = None,
        description: Optional[str] = None,
    ) -> UploadModel:
        fs = self.get_gridfs_client()

        file_id = await fs.upload_from_stream(
            filename = file.filename,
            source = file.file,
            metadata ={"contentType": file.content_type},
        )

        doc = UploadModel(
            filename=file.filename,
            content_type=file.content_type,
            description=description,
            upload_id=file_id,
        )
        await doc.insert()
        return doc

    async def update_document(
        self,
        model: Type[D],
        payload: T,
        user: User,
    ) -> D:
        if not is_pydantic_object_id(payload.id):
            raise ValueError("Invalid document ID")

        existing = await model.get(payload.id)

        if existing is None:
            payload.created_by = user.id

        payload.updated_by = user.id

        doc = model(**payload.model_dump())
        await doc.save()
        return doc

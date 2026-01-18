from contextlib import asynccontextmanager
from typing import Optional, Dict, Any, AsyncIterator, Type, TypeVar

from pydantic import BaseModel, ConfigDict
from fastapi import UploadFile

from pymongo.asynchronous import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.asynchronous.gridfs import AsyncGridFSBucket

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
from smartai.core.utils.helpers import is_pydantic_object_id
from smartai.server.alkuistore.schemas import AlkuistoreModel
from smartai.server.email.schemas import EmailModel
from smartai.server.gateways.schemas import UssdModel
from smartai.server.metadata.schemas import MetadataModel
from smartai.server.uischemas.schemas import UiSchemasModel
from smartai.server.uploads.schemas import UploadModel
from smartai.server.schemas.schemas import SchemasModel
from smartai.utils.config import sync_init_config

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
]


class MongoDBManager(BaseModel):
    """
    Application-level MongoDB manager.
    Lifecycle controlled by FastAPI lifespan.
    """

    db_name: str = "alkuiserver"

    client: Optional[AsyncMongoClient] = None
    database: Optional[AsyncDatabase] = None

    model_config = ConfigDict(
        arbitrary_types_allowed=True,
        extra="ignore",
    )

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------

    def _load_config(self) -> Dict[str, Any]:
        cfg = sync_init_config()["database"]

        return {
            "host": cfg.get("url", "localhost"),
            "port": int(cfg.get("port", 27017)),
            "username": cfg.get("user", "admin"),
            "password": cfg.get("password", ""),
            "authSource": cfg.get("authSource", "admin"),
            **cfg.get("options", {}),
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
        self.database = self.client[self.db_name]

        # Initialize Beanie exactly once
        await init_beanie(
            database=self.database,
            document_models=ALL_BEANIE_MODELS,
        )

        # Health check
        ping = await self.database.command("ping")
        if ping.get("ok") != 1:
            raise RuntimeError("MongoDB ping failed")

        print("✅ MongoDB + Beanie initialized (PyMongo async)")

    async def close(self) -> None:
        """
        Gracefully close Mongo connection.
        """
        if self.client:
            await self.client.close()
            self.client = None
            self.database = None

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

    # ------------------------------------------------------------------
    # Utilities
    # ------------------------------------------------------------------

    def get_gridfs_client(self) -> AsyncGridFSBucket:
        if not self.database:
            raise RuntimeError("MongoDB not initialized")
        return AsyncGridFSBucket(self.database)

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

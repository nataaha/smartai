from __future__ import annotations

import io
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated, Any, Dict

import boto3
import pyarrow as pa
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import (
    FastAPI,
    File,
    Form,
    HTTPException,
    UploadFile,
    status,
    Depends,
    APIRouter
)
from fastapi.responses import JSONResponse
from pyiceberg.catalog.rest import RestCatalog
from pyiceberg.exceptions import NoSuchTableError
from pyiceberg.schema import Schema
from pyiceberg.types import (
    DoubleType,
    LongType,
    NestedField,
    StringType,
    TimestampType,
    IntegerType,
)
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from smartai.auth.utils import get_current_user


# ── Configuration ────────────────────────────────────────────────────────────

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # AWS
    aws_access_key_id: str
    aws_secret_access_key: str
    aws_region: str = "us-east-1"
    s3_bucket_name: str
    s3_image_prefix: str = "images"

    # Iceberg (REST catalog — works with Gravitino, Polaris, or a local REST server)
    iceberg_catalog_uri: str          # e.g. http://localhost:8090/iceberg
    iceberg_warehouse: str            # e.g. s3://my-bucket/warehouse
    iceberg_namespace: str = "bronze"
    iceberg_table: str = "observations"

    # Optional Gravitino metalake (leave empty if using a plain REST catalog)
    gravitino_metalake: str = ""


# ── App state (shared catalog + S3 client) ───────────────────────────────────

class AppState:
    catalog: RestCatalog
    table_identifier: tuple[str, ...]
    s3: boto3.client
    s3_settings: Dict[str, Any]
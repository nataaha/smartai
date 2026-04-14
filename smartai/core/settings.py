from __future__ import annotations

from typing import Any, Dict

import boto3

from pyiceberg.catalog.rest import RestCatalog
from pydantic_settings import BaseSettings, SettingsConfigDict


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
"""One-time Gravitino setup: create the metalake and an Iceberg catalog whose
backend is S3. After this runs, PyIceberg's REST client (see iceberg_sink.py)
can create namespaces and tables against Gravitino.
"""
from __future__ import annotations

import logging
from typing import Optional

from httpx import URL, AsyncClient, HTTPError
from pydantic import BaseModel, ConfigDict

from smartai.core.settings import AWSSettings, Settings

logger = logging.getLogger(__name__)


class GravitinoSettings(BaseModel):
    """Typed config for Gravitino bootstrap — the single source of truth."""

    metalake: str = "default"
    catalog: str = "default"
    #: Backing catalog store Gravitino should use for Iceberg metadata.
    catalog_backend: str = "rest"  # or "jdbc"/"hive" per your deployment
    catalog_uri: str = "http://127.0.0.1:8090"
    rest_uri: str = "http://127.0.0.1:9001/iceberg/"
    io_impl: str = "org.apache.iceberg.aws.s3.S3FileIO"
    warehouse: str = ""
    aws: AWSSettings

    @classmethod
    def from_settings(cls, settings: Settings) -> "GravitinoSettings":
        return cls(
            metalake=settings.iceberg.metalake or "default",
            catalog=settings.iceberg.catalog or "default",
            catalog_uri=settings.iceberg.catalog_uri,
            rest_uri=settings.iceberg.rest_catalog_uri,
            warehouse=settings.aws.s3_warehouse or settings.iceberg.warehouse,
            aws=settings.aws,
        )

    def catalog_payload(self) -> dict:
        """Build the Gravitino catalog-creation body from validated fields."""
        properties = {
            "catalog-backend": self.catalog_backend,
            "uri": self.catalog_uri,
            "warehouse": self.warehouse or self.aws.s3_warehouse,
            "io-impl": self.io_impl,
            "s3-region": self.aws.region,
            "s3-access-key-id": self.aws.access_key_id,
            "s3-secret-access-key": self.aws.secret_access_key,
            "s3-path-style-access": str(self.aws.s3_path_style_access).lower(),
        }
        if self.aws.endpoint_url:
            properties["s3-endpoint"] = self.aws.endpoint_url
        return {
            "name": self.catalog,
            "type": "RELATIONAL",
            "provider": "lakehouse-iceberg",
            "comment": "Iceberg tables on S3",
            "properties": properties,
        }


class GravitinoBootstrap(BaseModel):
    """Idempotent Gravitino metalake + Iceberg-on-S3 catalog setup."""

    settings: GravitinoSettings
    base_url: str | URL = "http://localhost:8090"
    timeout: float = 15.0

    model_config = ConfigDict(arbitrary_types_allowed=True)

    @property
    def _metalake(self) -> str:
        return self.settings.metalake

    def _client(self, **kwargs) -> AsyncClient:
        return AsyncClient(base_url=str(self.base_url), timeout=self.timeout, **kwargs)

    async def run(self) -> None:
        """Ensure the metalake and catalog both exist. Safe to call repeatedly."""
        async with self._client() as client:
            await self._ensure_metalake(client)
            await self._ensure_catalog(client)
        logger.info("gravitino bootstrap complete")

    async def _ensure_metalake(self, client: AsyncClient) -> None:
        if not self._metalake:
            logger.info("metalake not defined; skipping")
            return

        response = await client.get(f"/api/metalakes/{self._metalake}")
        if response.status_code == 200:
            logger.info("metalake '%s' already exists", self._metalake)
            return

        created = await client.post(
            "/api/metalakes",
            json={
                "name": self._metalake,
                "comment": "Overhead infrastructure lakehouse",
                "properties": {},
            },
        )
        created.raise_for_status()
        logger.info("created metalake '%s'", self._metalake)

    async def _ensure_catalog(self, client: AsyncClient) -> None:
        catalog = self.settings.catalog
        if not (catalog and self._metalake):
            logger.info("catalog not defined; skipping")
            return

        response = await client.get(f"/api/metalakes/{self._metalake}/catalogs/{catalog}")
        if response.status_code == 200:
            logger.info("catalog '%s' already exists", catalog)
            await self._sync_s3_properties(client, response.json().get("catalog", {}))
            return

        created = await client.post(
            f"/api/metalakes/{self._metalake}/catalogs",
            json=self.settings.catalog_payload(),
        )
        created.raise_for_status()
        logger.info("created catalog '%s'", catalog)

    async def _sync_s3_properties(self, client: AsyncClient, existing: dict) -> None:
        """Bring an existing catalog's S3 addressing in line with the config.

        The catalog is only created once, so switching from MinIO to AWS S3 (or
        fixing the region) would otherwise leave the old s3-region/s3-endpoint in
        place and every metadata write would fail with an S3 301 redirect.
        """
        current = existing.get("properties") or {}
        wanted = self.settings.catalog_payload()["properties"]
        updates: list[dict] = []
        for key in _S3_ADDRESSING_KEYS:
            if key in wanted:
                if current.get(key) != wanted[key]:
                    updates.append({"@type": "setProperty", "property": key, "value": wanted[key]})
            elif key in current:
                updates.append({"@type": "removeProperty", "property": key})
        if not updates:
            return

        catalog = self.settings.catalog
        response = await client.put(
            f"/api/metalakes/{self._metalake}/catalogs/{catalog}", json={"updates": updates}
        )
        if response.is_error:
            logger.warning(
                "could not update S3 properties of catalog '%s' (%s): %s",
                catalog,
                response.status_code,
                response.text,
            )
            return
        logger.info(
            "updated catalog '%s' properties: %s",
            catalog,
            ", ".join(u["property"] for u in updates),
        )


# Non-secret properties that decide where the catalog's S3FileIO sends requests.
_S3_ADDRESSING_KEYS = ("s3-region", "s3-endpoint", "s3-path-style-access")


async def bootstrap_gravitino(settings: Settings) -> Optional[GravitinoBootstrap]:
    """Best-effort bootstrap; logs and returns None if Gravitino is unreachable."""
    if not settings.iceberg.bootstrap_catalog:
        logger.info("gravitino bootstrap disabled; using the REST server's own catalog")
        return None
    bootstrap = GravitinoBootstrap(
        base_url=settings.iceberg.catalog_uri,
        settings=GravitinoSettings.from_settings(settings),
    )
    try:
        await bootstrap.run()
        return bootstrap
    except (HTTPError, OSError) as exc:
        logger.warning("gravitino bootstrap skipped: %s", exc)
        return None

"""S3 object storage for raw image bytes.

Images are large and binary; they do NOT belong on the Kafka topic. We store the
bytes in S3 keyed by a content-addressable path and pass only the URI downstream.

boto3 is synchronous, so blocking calls are offloaded to a thread via
``asyncio.to_thread`` to avoid stalling the event loop.
"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import TYPE_CHECKING, AsyncIterator, Final, Optional

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from smartai.core.settings import Settings

if TYPE_CHECKING:
    from mypy_boto3_s3.client import S3Client

logger = logging.getLogger(__name__)

_EXTENSIONS: Final[dict[str, str]] = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/tiff": "tiff",
    "application/pdf": "pdf",
}


class AWSS3Manager:
    def __init__(self, settings: Settings) -> None:
        self._settings: Final[Settings] = settings
        self._session: Final[boto3.Session] = boto3.Session()
        self._client: Optional["S3Client"] = None

    @property
    def bucket(self) -> str:
        return self._settings.aws.s3_bucket_name

    @property
    def image_prefix(self) -> str:
        return self._settings.aws.s3_image_prefix

    def _new_client(self) -> "S3Client":
        return self._session.client("s3", **self._settings.aws.boto3_kwargs())

    @property
    def client(self) -> "S3Client":
        """The boto3 client, created on first use.

        Creating a client is a local operation (no network round trip), so it is
        safe to do lazily — this keeps the manager usable whether or not the
        caller went through :meth:`connect`.
        """
        if self._client is None:
            self._client = self._new_client()
        return self._client

    @asynccontextmanager
    async def connect(self) -> AsyncIterator["AWSS3Manager"]:
        client = self._new_client()
        self._client = client
        try:
            await self.ensure_bucket()
            yield self
        finally:
            self._client = None
            await asyncio.to_thread(client.close)

    def build_key(self, device_id: str, capture_id: str, content_type: str) -> str:
        ext = _EXTENSIONS.get((content_type or "").lower(), "bin")
        day = datetime.now(timezone.utc).strftime("%Y/%m/%d")
        # Partition by day + device for cheap lifecycle rules and listing.
        prefix = self.image_prefix.strip("/")
        head = f"{prefix}/" if prefix else ""
        return f"{head}raw/{day}/{device_id}/{capture_id}.{ext}"

    def uri(self, key: str) -> str:
        return f"s3://{self.bucket}/{key}"

    async def put(self, key: str, data: bytes, content_type: str, **metadata: str) -> str:
        """Store the bytes and return their `s3://` URI."""
        kwargs: dict = {
            "Bucket": self.bucket,
            "Key": key,
            "Body": data,
            "ContentType": content_type,
        }
        if metadata:
            kwargs["Metadata"] = {k.replace("_", "-"): str(v) for k, v in metadata.items()}
        await asyncio.to_thread(lambda: self.client.put_object(**kwargs))
        return self.uri(key)

    def key_from_uri(self, s3_uri: str) -> Optional[str]:
        """Object key inside our bucket for an `s3://bucket/key` URI, else None."""
        prefix = f"s3://{self.bucket}/"
        return s3_uri[len(prefix) :] if s3_uri.startswith(prefix) else None

    async def presigned_url(self, key: str, expires_in: int = 3600) -> Optional[str]:
        """Short-lived https URL for an object, so clients can fetch it directly.

        Signing is local (no network round trip) but still CPU work, so it is
        offloaded like the other boto3 calls. Returns None if signing fails — a
        missing URL must not fail the query that asked for it.
        """
        try:
            return await asyncio.to_thread(
                self.client.generate_presigned_url,
                "get_object",
                Params={"Bucket": self.bucket, "Key": key},
                ExpiresIn=expires_in,
            )
        except (BotoCoreError, ClientError):
            logger.warning("could not presign %s", key, exc_info=True)
            return None

    def photo_key(self, sha256: str, content_type: str, folder: str = "photos") -> str:
        """Content-addressed key, so the same photo is stored once however often it is sent."""
        ext = _EXTENSIONS.get((content_type or "").lower(), "bin")
        prefix = self.image_prefix.strip("/")
        head = f"{prefix}/" if prefix else ""
        return f"{head}{folder.strip('/')}/{sha256[:2]}/{sha256}.{ext}"

    def public_url(self, key: str, base_url: Optional[str] = None) -> str:
        """Stable https URL for an object: `base_url` (a CDN) or the S3 endpoint."""
        if base_url:
            return f"{base_url.rstrip('/')}/{key}"
        return self._settings.s3_http_url(self.uri(key))

    async def get_bytes(self, key: str) -> bytes:
        def _read() -> bytes:
            response = self.client.get_object(Bucket=self.bucket, Key=key)
            with response["Body"] as body:
                return body.read()

        return await asyncio.to_thread(_read)

    async def exists(self, key: str) -> bool:
        try:
            await asyncio.to_thread(self.client.head_object, Bucket=self.bucket, Key=key)
            return True
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self.client.delete_object, Bucket=self.bucket, Key=key)

    async def delete_prefix(self, prefix: str) -> int:
        """Delete every object under `prefix`; returns the number removed."""
        response = await asyncio.to_thread(
            self.client.list_objects_v2, Bucket=self.bucket, Prefix=prefix
        )
        objects = response.get("Contents", [])
        for obj in objects:
            await self.delete(obj["Key"])
        return len(objects)

    async def ensure_bucket(self) -> None:
        bucket = self.bucket
        if not bucket:
            logger.warning("no S3 bucket configured (aws.bucket_name); uploads will fail")
            return
        try:
            await asyncio.to_thread(self.client.head_bucket, Bucket=bucket)
            return
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code not in {"404", "NoSuchBucket", "NotFound"}:
                logger.warning("cannot verify S3 bucket %s: %s", bucket, exc)
                return
        except BotoCoreError as exc:
            logger.warning("cannot reach S3 to verify bucket %s: %s", bucket, exc)
            return

        try:
            await asyncio.to_thread(self._create_bucket, bucket)
            logger.info("created S3 bucket %s", bucket)
        except (BotoCoreError, ClientError) as exc:
            logger.warning("failed to create S3 bucket %s: %s", bucket, exc)

    def _create_bucket(self, bucket: str) -> None:
        region = self._settings.aws.region
        # us-east-1 rejects an explicit LocationConstraint.
        if region and region != "us-east-1":
            self.client.create_bucket(
                Bucket=bucket, CreateBucketConfiguration={"LocationConstraint": region}
            )
        else:
            self.client.create_bucket(Bucket=bucket)

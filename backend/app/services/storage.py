import re
import uuid
from dataclasses import dataclass
from functools import lru_cache

import anyio
import boto3
from botocore.client import BaseClient
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError

from app.core.config import get_settings

settings = get_settings()

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class StoredObjectInfo:
    size: int
    content_type: str | None


def build_object_key(workspace_id: uuid.UUID, document_id: uuid.UUID, filename: str) -> str:
    """Namespace object keys by workspace and document UUID to prevent collisions."""
    safe_name = _SAFE_FILENAME_RE.sub("_", filename).strip("._") or "document"
    return f"workspaces/{workspace_id}/documents/{document_id}/{safe_name[:120]}"


class ObjectStorageService:
    """Async-safe wrapper around S3/MinIO using boto3 + anyio worker threads."""

    def __init__(self) -> None:
        boto_cfg = BotoConfig(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
        )
        common_kwargs = {
            "service_name": "s3",
            "aws_access_key_id": settings.S3_ACCESS_KEY,
            "aws_secret_access_key": settings.S3_SECRET_KEY,
            "region_name": settings.S3_REGION,
            "config": boto_cfg,
        }
        self._internal: BaseClient = boto3.client(
            endpoint_url=settings.S3_ENDPOINT_URL,
            **common_kwargs,
        )
        # Signing client uses the browser-facing URL so SigV4 Host matches client PUT/GET.
        self._public: BaseClient = boto3.client(
            endpoint_url=settings.S3_PUBLIC_ENDPOINT_URL,
            **common_kwargs,
        )
        self.bucket = settings.S3_BUCKET

    def _ensure_bucket_sync(self) -> None:
        try:
            self._internal.head_bucket(Bucket=self.bucket)
        except ClientError as exc:
            error_code = str(exc.response.get("Error", {}).get("Code", ""))
            if error_code not in {"404", "NoSuchBucket"}:
                raise
            self._internal.create_bucket(Bucket=self.bucket)

        # Allow direct browser PUT/GET from the React origin via presigned URLs.
        try:
            self._internal.put_bucket_cors(
                Bucket=self.bucket,
                CORSConfiguration={
                    "CORSRules": [
                        {
                            "AllowedOrigins": [settings.FRONTEND_ORIGIN],
                            "AllowedMethods": ["GET", "PUT", "HEAD"],
                            "AllowedHeaders": ["*"],
                            "ExposeHeaders": ["ETag"],
                            "MaxAgeSeconds": 3600,
                        }
                    ]
                },
            )
        except ClientError:
            # Some S3-compatible providers configure CORS externally; ignore if unsupported.
            pass

    async def ensure_bucket_exists(self) -> None:
        """Idempotently create the private bucket and configure CORS on startup."""
        await anyio.to_thread.run_sync(self._ensure_bucket_sync)

    def _head_bucket_sync(self) -> bool:
        self._internal.head_bucket(Bucket=self.bucket)
        return True

    async def check_bucket_reachable(self) -> bool:
        """Verify S3/MinIO/B2/R2 bucket connectivity across any S3-compatible provider."""
        return await anyio.to_thread.run_sync(self._head_bucket_sync)

    def create_presigned_put_url(
        self, object_key: str, content_type: str, content_length: int
    ) -> str:
        """Generate a short-lived presigned PUT URL (pure local HMAC signing)."""
        return self._public.generate_presigned_url(
            ClientMethod="put_object",
            Params={
                "Bucket": self.bucket,
                "Key": object_key,
                "ContentType": content_type,
                "ContentLength": content_length,
            },
            ExpiresIn=settings.PRESIGNED_PUT_TTL_SECONDS,
        )

    def create_presigned_get_url(self, object_key: str) -> str:
        """Generate a short-lived presigned GET URL for direct browser viewing."""
        return self._public.generate_presigned_url(
            ClientMethod="get_object",
            Params={"Bucket": self.bucket, "Key": object_key},
            ExpiresIn=settings.PRESIGNED_GET_TTL_SECONDS,
        )

    def _head_object_sync(self, object_key: str) -> StoredObjectInfo | None:
        try:
            resp = self._internal.head_object(Bucket=self.bucket, Key=object_key)
        except ClientError as exc:
            error_code = str(exc.response.get("Error", {}).get("Code", ""))
            if error_code in {"404", "NoSuchKey", "NotFound"}:
                return None
            raise
        return StoredObjectInfo(
            size=int(resp["ContentLength"]),
            content_type=resp.get("ContentType"),
        )

    async def head_object(self, object_key: str) -> StoredObjectInfo | None:
        """Check whether an uploaded object exists in storage and return its size."""
        return await anyio.to_thread.run_sync(self._head_object_sync, object_key)

    def _delete_object_sync(self, object_key: str) -> None:
        self._internal.delete_object(Bucket=self.bucket, Key=object_key)

    async def delete_object(self, object_key: str) -> None:
        """Delete an object from storage (no-op if already absent)."""
        await anyio.to_thread.run_sync(self._delete_object_sync, object_key)

    def _download_bytes_sync(self, object_key: str) -> bytes:
        resp = self._internal.get_object(Bucket=self.bucket, Key=object_key)
        return resp["Body"].read()

    async def download_bytes(self, object_key: str) -> bytes:
        """Download raw file bytes from storage for worker ingestion."""
        return await anyio.to_thread.run_sync(self._download_bytes_sync, object_key)

    def _upload_bytes_sync(self, object_key: str, data: bytes, content_type: str) -> None:
        self._internal.put_object(
            Bucket=self.bucket,
            Key=object_key,
            Body=data,
            ContentType=content_type,
        )

    async def upload_bytes(self, object_key: str, data: bytes, content_type: str) -> None:
        """Upload bytes directly from the backend (used for demo workspace seeding)."""
        await anyio.to_thread.run_sync(self._upload_bytes_sync, object_key, data, content_type)


@lru_cache
def get_storage_service() -> ObjectStorageService:
    """Return a singleton ObjectStorageService instance."""
    return ObjectStorageService()

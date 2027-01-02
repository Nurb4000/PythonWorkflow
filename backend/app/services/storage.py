"""File storage: local disk (default) or S3-compatible object storage.

Local disk is the default and keeps the current files and paths, so small and
medium installs need no change. Set STORAGE_BACKEND=s3 to store new files in an
S3-compatible bucket (AWS S3, MinIO, Ceph, and so on). boto3 is imported only
when the S3 backend is used.

References stored in the database:

* local backend: the file path on disk (same as before);
* S3 backend: the object key, for example ``form_uploads/<name>``.

Existing files on local disk are not uploaded to the bucket automatically. Copy
them into the bucket with the same keys before you switch an install to S3.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)


class StorageError(RuntimeError):
    """Raised when the configured storage backend cannot complete an action."""


class FileStorage:
    """Small async storage facade over local disk or an S3-compatible bucket."""

    def __init__(self, client_factory: Optional[Callable[[], Any]] = None):
        self._client_factory = client_factory
        self._client = None
        self._client_key = None

    @property
    def is_remote(self) -> bool:
        from app.core.config import settings

        return (getattr(settings, "storage_backend", "local") or "local").strip().lower() == "s3"

    # ------------------------------------------------------------------ S3
    def _client_config(self) -> tuple:
        from app.core.config import settings

        return (
            getattr(settings, "s3_bucket", "") or "",
            getattr(settings, "s3_region", "") or "",
            getattr(settings, "s3_endpoint_url", "") or "",
            getattr(settings, "s3_access_key_id", "") or "",
            getattr(settings, "s3_secret_access_key", "") or "",
            getattr(settings, "s3_addressing_style", "auto") or "auto",
        )

    def _get_client(self):
        """Return a cached boto3 S3 client. Raises StorageError on problems."""
        if self._client_factory is not None:
            return self._client_factory()
        config = self._client_config()
        if self._client is not None and self._client_key == config:
            return self._client
        bucket, region, endpoint, access_key, secret_key, style = config
        if not bucket:
            raise StorageError("S3_BUCKET must be set when STORAGE_BACKEND=s3")
        try:
            import boto3
            from botocore.config import Config
        except ImportError as exc:  # pragma: no cover - depends on image build
            raise StorageError(
                "boto3 is required for STORAGE_BACKEND=s3; install backend/requirements.txt"
            ) from exc
        kwargs: dict[str, Any] = {}
        if region:
            kwargs["region_name"] = region
        if endpoint:
            kwargs["endpoint_url"] = endpoint
        if access_key and secret_key:
            kwargs["aws_access_key_id"] = access_key
            kwargs["aws_secret_access_key"] = secret_key
        if style in ("path", "virtual"):
            kwargs["config"] = Config(s3={"addressing_style": style})
        client = boto3.client("s3", **kwargs)
        self._client = client
        self._client_key = config
        return client

    def _full_key(self, key: str) -> str:
        from app.core.config import settings

        prefix = (getattr(settings, "s3_prefix", "") or "").strip("/")
        key = key.lstrip("/")
        return f"{prefix}/{key}" if prefix else key

    def _bucket(self) -> str:
        from app.core.config import settings

        return getattr(settings, "s3_bucket", "") or ""

    def _s3_put(self, key: str, data: bytes, content_type: str | None) -> None:
        client = self._get_client()
        kwargs: dict[str, Any] = {"Bucket": self._bucket(), "Key": self._full_key(key), "Body": data}
        if content_type:
            kwargs["ContentType"] = content_type
        client.put_object(**kwargs)

    def _s3_get(self, key: str) -> bytes | None:
        client = self._get_client()
        try:
            resp = client.get_object(Bucket=self._bucket(), Key=self._full_key(key))
        except Exception as exc:  # noqa: BLE001 - botocore ClientError without import
            code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
            if code in ("NoSuchKey", "404", "NotFound"):
                return None
            raise
        return resp["Body"].read()

    def _s3_delete(self, key: str) -> None:
        client = self._get_client()
        client.delete_object(Bucket=self._bucket(), Key=self._full_key(key))

    def _s3_delete_older_than(self, prefix: str, cutoff_ts: float) -> int:
        client = self._get_client()
        full_prefix = self._full_key(prefix)
        if not full_prefix.endswith("/"):
            full_prefix += "/"
        removed = 0
        token = None
        while True:
            kwargs: dict[str, Any] = {"Bucket": self._bucket(), "Prefix": full_prefix}
            if token:
                kwargs["ContinuationToken"] = token
            resp = client.list_objects_v2(**kwargs)
            for obj in resp.get("Contents", []) or []:
                modified = obj.get("LastModified")
                stamp = modified.timestamp() if isinstance(modified, datetime) else float(modified or 0)
                if stamp < cutoff_ts:
                    client.delete_object(Bucket=self._bucket(), Key=obj["Key"])
                    removed += 1
            if not resp.get("IsTruncated"):
                break
            token = resp.get("NextContinuationToken")
        return removed

    # ----------------------------------------------------------- public API
    async def write(
        self,
        local_path: str,
        key: str,
        data: bytes,
        *,
        content_type: str | None = None,
    ) -> str:
        """Store bytes and return the reference to persist in the database.

        Local backend: writes ``local_path`` and returns it (same as before).
        S3 backend: uploads ``data`` under ``key`` and returns ``key``.
        """
        if self.is_remote:
            try:
                await asyncio.to_thread(self._s3_put, key, data, content_type)
            except StorageError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise StorageError(f"Failed to upload object {key}: {exc}") from exc
            return key
        path = local_path
        await asyncio.to_thread(_local_write, path, data)
        return path

    async def read(self, ref: str, key: str) -> bytes | None:
        """Return bytes for a stored reference, or None when it is missing."""
        if self.is_remote:
            try:
                return await asyncio.to_thread(self._s3_get, key)
            except StorageError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed to read object %s: %s", key, exc)
                return None
        return await asyncio.to_thread(_local_read, ref)

    async def delete(self, ref: str, key: str) -> None:
        """Delete one stored file. Missing files are ignored."""
        if self.is_remote:
            try:
                await asyncio.to_thread(self._s3_delete, key)
            except StorageError:
                raise
            except Exception:  # noqa: BLE001
                logger.exception("Failed to delete object %s", key)
            return
        await asyncio.to_thread(_local_delete, ref)

    async def delete_older_than(self, local_dir: str, key_prefix: str, cutoff_ts: float) -> int:
        """Delete files older than ``cutoff_ts``. Returns the count removed."""
        if self.is_remote:
            try:
                return await asyncio.to_thread(self._s3_delete_older_than, key_prefix, cutoff_ts)
            except StorageError:
                raise
            except Exception:  # noqa: BLE001
                logger.exception("Failed to prune objects under %s", key_prefix)
                return 0
        return await asyncio.to_thread(_local_delete_older_than, local_dir, cutoff_ts)


def _local_write(path: str, data: bytes) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def _local_read(path: str) -> bytes | None:
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except FileNotFoundError:
        return None


def _local_delete(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError:
        logger.warning("Failed to remove file %s", path)


def _local_delete_older_than(directory: str, cutoff_ts: float) -> int:
    if not os.path.isdir(directory):
        return 0
    removed = 0
    for name in os.listdir(directory):
        path = os.path.join(directory, name)
        try:
            if os.path.isfile(path) and os.path.getmtime(path) < cutoff_ts:
                os.remove(path)
                removed += 1
        except OSError:
            logger.warning("Failed to remove stale file %s", path)
    return removed


# Process-wide storage instance. Reads settings on each call so tests and
# runtime overrides that monkeypatch settings take effect.
storage = FileStorage()

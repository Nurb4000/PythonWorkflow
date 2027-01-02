"""Object storage tests (Phase 2): local disk default and S3-compatible option.

Local disk must keep the exact current paths. S3 is opt-in and tested with a
fake client, so the test suite needs no network or bucket.
"""
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.core.config import Settings, settings, validate_startup_config
from app.services.storage import FileStorage, StorageError


class _FakeClientError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class _FakeBody:
    def __init__(self, data: bytes):
        self._data = data

    def read(self) -> bytes:
        return self._data


class _FakeS3:
    """Minimal in-memory S3 client for put/get/delete/list."""

    def __init__(self):
        self.objects: dict[tuple[str, str], tuple[bytes, datetime]] = {}

    def put_object(self, Bucket, Key, Body, ContentType=None):
        self.objects[(Bucket, Key)] = (
            Body,
            datetime.now(timezone.utc),
        )

    def get_object(self, Bucket, Key):
        entry = self.objects.get((Bucket, Key))
        if entry is None:
            raise _FakeClientError("NoSuchKey")
        return {"Body": _FakeBody(entry[0])}

    def delete_object(self, Bucket, Key):
        self.objects.pop((Bucket, Key), None)

    def list_objects_v2(self, Bucket, Prefix="", ContinuationToken=None):
        contents = [
            {"Key": key, "LastModified": modified}
            for (bucket, key), (_data, modified) in self.objects.items()
            if bucket == Bucket and key.startswith(Prefix)
        ]
        return {"Contents": contents, "IsTruncated": False}


def _use_s3(monkeypatch, client):
    monkeypatch.setattr(settings, "storage_backend", "s3")
    monkeypatch.setattr(settings, "s3_bucket", "test-bucket")
    monkeypatch.setattr(settings, "s3_prefix", "pw")
    return FileStorage(client_factory=lambda: client)


@pytest.mark.asyncio
async def test_local_backend_keeps_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_backend", "local")
    store = FileStorage()
    path = str(tmp_path / "form_uploads" / "a.txt")

    ref = await store.write(path, "form_uploads/a.txt", b"hello")
    assert ref == path
    assert store.is_remote is False
    assert (tmp_path / "form_uploads" / "a.txt").read_bytes() == b"hello"

    assert await store.read(ref, "form_uploads/a.txt") == b"hello"
    await store.delete(ref, "form_uploads/a.txt")
    assert not os.path.exists(path)
    assert await store.read(ref, "form_uploads/a.txt") is None


@pytest.mark.asyncio
async def test_local_cleanup_prunes_old_files_only(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_backend", "local")
    store = FileStorage()
    old = tmp_path / "old.csv"
    new = tmp_path / "new.csv"
    old.write_bytes(b"old")
    new.write_bytes(b"new")
    old_time = (datetime.now() - timedelta(days=40)).timestamp()
    os.utime(old, (old_time, old_time))

    removed = await store.delete_older_than(str(tmp_path), "exports/reports", old_time + 86400)
    assert removed == 1
    assert not old.exists()
    assert new.exists()


@pytest.mark.asyncio
async def test_s3_backend_stores_by_key_with_prefix(monkeypatch):
    client = _FakeS3()
    store = _use_s3(monkeypatch, client)

    ref = await store.write("/local/ignored.txt", "form_uploads/a.txt", b"data")
    assert ref == "form_uploads/a.txt"
    assert store.is_remote is True
    assert ("test-bucket", "pw/form_uploads/a.txt") in client.objects

    assert await store.read(ref, "form_uploads/a.txt") == b"data"
    assert await store.read("missing", "form_uploads/missing.txt") is None

    await store.delete(ref, "form_uploads/a.txt")
    assert ("test-bucket", "pw/form_uploads/a.txt") not in client.objects
    # Deleting a missing object does not raise.
    await store.delete(ref, "form_uploads/a.txt")


@pytest.mark.asyncio
async def test_s3_cleanup_prunes_old_objects_under_prefix(monkeypatch):
    client = _FakeS3()
    store = _use_s3(monkeypatch, client)
    old_time = datetime.now(timezone.utc) - timedelta(days=40)
    new_time = datetime.now(timezone.utc)
    client.objects[("test-bucket", "pw/exports/reports/old.csv")] = (b"old", old_time)
    client.objects[("test-bucket", "pw/exports/reports/new.csv")] = (b"new", new_time)
    client.objects[("test-bucket", "pw/other/old.txt")] = (b"keep", old_time)

    cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).timestamp()
    removed = await store.delete_older_than("/ignored", "exports/reports", cutoff)

    assert removed == 1
    assert ("test-bucket", "pw/exports/reports/old.csv") not in client.objects
    assert ("test-bucket", "pw/exports/reports/new.csv") in client.objects
    assert ("test-bucket", "pw/other/old.txt") in client.objects


@pytest.mark.asyncio
async def test_s3_requires_bucket(monkeypatch):
    monkeypatch.setattr(settings, "storage_backend", "s3")
    monkeypatch.setattr(settings, "s3_bucket", "")
    store = FileStorage()
    with pytest.raises(StorageError, match="S3_BUCKET"):
        await store.write("/tmp/x", "x", b"1")


def test_storage_settings_validation():
    assert Settings().storage_backend == "local"
    assert Settings(storage_backend="s3", s3_bucket="b").storage_backend == "s3"
    with pytest.raises(ValueError, match="STORAGE_BACKEND"):
        Settings(storage_backend="ftp")
    with pytest.raises(ValueError, match="S3_ADDRESSING_STYLE"):
        Settings(s3_addressing_style="nope")


def test_production_s3_requires_bucket():
    base = dict(
        environment="production",
        debug=False,
        secret_key="s" * 48,
        rate_limiter_backend="redis",
        redis_url="redis://redis:6379/0",
        cors_origins=["https://workflow.example.com"],
        frontend_url="https://workflow.example.com",
        scheduler_job_store_url="postgresql://u:p@postgres:5432/db",
    )
    validate_startup_config(Settings(**base, storage_backend="local"))
    with pytest.raises(RuntimeError, match="S3_BUCKET"):
        validate_startup_config(Settings(**base, storage_backend="s3", s3_bucket=""))
    validate_startup_config(Settings(**base, storage_backend="s3", s3_bucket="bucket"))


def test_task_attachment_key_handles_paths_and_keys():
    from app.api.tasks import _task_attachment_key

    assert _task_attachment_key("/app/backend_data/task_attachments/abc_x.txt") == (
        "task_attachments/abc_x.txt"
    )
    assert _task_attachment_key("task_attachments/abc_x.txt") == "task_attachments/abc_x.txt"


def test_repo_docs_document_object_storage():
    here = Path(__file__).resolve()
    root = next(p for p in [here] + list(here.parents) if (p / "README.md").is_file())
    doc = (root / "docs" / "deployment" / "production.md").read_text()
    assert "STORAGE_BACKEND" in doc
    env_example = (root / ".env.example").read_text()
    assert "STORAGE_BACKEND=local" in env_example

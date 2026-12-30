"""Fixtures for the extraction tests (the fake Claude client lives in claude_fakes.py).

The pipeline and review tests need the real S3 server (RustFS) because DuckDB
writes and reads the Parquet files over HTTP itself, which moto can't intercept.
Like tests/integration: skipped locally if RustFS is down, a failure in CI.
"""

import io
import os
import uuid
from collections.abc import Callable, Iterator

import httpx
import pytest
from claude_fakes import ai_enabled, fake_claude
from PIL import Image
from sqlalchemy.orm import Session, sessionmaker

from durango.config import get_s3_settings
from durango.db import models
from durango.extraction import pipeline
from durango.upload import storage

__all__ = ["ai_enabled", "fake_claude"]

ImageUploadFactory = Callable[..., models.FileMetadata]


def png_bytes(size: tuple[int, int] = (120, 80)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (240, 240, 230)).save(out, format="PNG")
    return out.getvalue()


@pytest.fixture
def real_s3(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A fresh bucket on the real S3 server for one test."""
    get_s3_settings.cache_clear()
    storage.get_s3_client.cache_clear()
    endpoint = get_s3_settings().endpoint_url
    try:
        httpx.get(f"{endpoint}/health", timeout=2)
    except httpx.HTTPError, TypeError:
        if os.environ.get("CI"):
            raise
        pytest.skip("S3 server not running (docker compose up -d)")

    bucket = f"test-{uuid.uuid4().hex[:12]}"
    monkeypatch.setenv("S3_BUCKET", bucket)
    get_s3_settings.cache_clear()
    storage.get_s3_client.cache_clear()
    s3 = storage.get_s3_client()
    s3.create_bucket(Bucket=bucket)
    yield
    for obj in s3.list_objects_v2(Bucket=bucket).get("Contents", []):
        s3.delete_object(Bucket=bucket, Key=obj["Key"])
    s3.delete_bucket(Bucket=bucket)
    get_s3_settings.cache_clear()
    storage.get_s3_client.cache_clear()


@pytest.fixture
def pipeline_db(
    session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The job opens its own sessions: point them at the test's rolled-back one."""
    monkeypatch.setattr(pipeline, "SessionLocal", session_factory)


@pytest.fixture
def image_upload(db: Session, real_s3: None, pipeline_db: None) -> ImageUploadFactory:
    """An image upload that finished uploading and waits for the job (PROCESSING)."""

    def make(
        user_id: int,
        body: bytes | None = None,
        workspace_id: int | None = None,
        upload_to_s3: bool = True,
    ) -> models.FileMetadata:
        body = png_bytes() if body is None else body
        upload = models.FileMetadata(
            user_id=user_id,
            workspace_id=workspace_id,
            title="tally sheet",
            original_filename="tally.png",
            content_type="image/png",
            size_bytes=len(body),
            storage_key=storage.raw_key(user_id, ".png"),
            status=models.DataStatus.PROCESSING,
        )
        db.add(upload)
        db.commit()
        if upload_to_s3:
            storage.get_s3_client().put_object(
                Bucket=get_s3_settings().bucket,
                Key=upload.storage_key,
                Body=body,
                ContentType="image/png",
            )
        return upload

    return make

"""Fixtures for the extraction tests (the fake Claude client lives in claude_fakes.py).

The pipeline and review tests need the real S3 server (RustFS) because DuckDB
writes and reads the Parquet files over HTTP itself, which moto can't intercept:
they use the shared `real_s3` fixture from tests/conftest.py.
"""

import io
from collections.abc import Callable

import pytest
from claude_fakes import ai_enabled, fake_claude
from PIL import Image
from sqlalchemy.orm import Session

from durango.config import get_s3_settings
from durango.db import models
from durango.upload import storage

__all__ = ["ai_enabled", "fake_claude"]

ImageUploadFactory = Callable[..., models.FileMetadata]


def png_bytes(size: tuple[int, int] = (120, 80)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (240, 240, 230)).save(out, format="PNG")
    return out.getvalue()


@pytest.fixture
def image_upload(db: Session, real_s3: None) -> ImageUploadFactory:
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

"""The background job: image upload in S3 -> Claude -> Parquet + metadata.

Contract for the job queue (see `extract_image`):
- Runs only when the upload is PROCESSING, so re-running is harmless (idempotent).
- Ends in READY (description only), NEEDS_REVIEW (a table a person must check),
  or FAILED (with a user-facing `error_message`).
- Raises `ExtractionRetryableError` for temporary problems and leaves the upload
  PROCESSING, so the queue can retry with backoff. When retries run out, the
  queue calls `mark_failed`.
"""

import logging

import duckdb
from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import delete
from sqlalchemy.orm import Session

from durango.config import get_ai_settings, get_s3_settings
from durango.db import models
from durango.db.database import SessionLocal
from durango.extraction import claude, tables
from durango.extraction.images import ImageRejectedError, prepare_image
from durango.upload.storage import get_s3_client, processed_key

logger = logging.getLogger(__name__)

IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp"}


class ExtractionRetryableError(Exception):
    """Temporary failure (AI rate limit/overload, network, storage): retry later."""


class _PermanentError(Exception):
    """Internal: stop and mark the upload FAILED with this (user-facing) message."""


def extract_image(upload_id: int) -> None:
    """Extract a description, tags and any table from one image upload."""
    # Its own session, like `process_upload`: a job outlives the HTTP request
    with SessionLocal() as db:
        upload = db.get(models.FileMetadata, upload_id)
        if upload is None or upload.status != models.DataStatus.PROCESSING:
            return  # already handled (or deleted): nothing to do
        if upload.content_type not in IMAGE_TYPES:
            return  # not ours; the processor registry shouldn't send it here

        settings = get_ai_settings()
        if not settings.extraction_enabled:
            # Same as before AI existed: the image is simply stored and viewable
            upload.status = models.DataStatus.READY
            db.commit()
            return

        try:
            _extract(db, upload)
        except _PermanentError as err:
            db.rollback()
            _fail(upload, str(err))
            db.commit()
            return
        except ExtractionRetryableError:
            db.rollback()  # stay PROCESSING so the retry passes the check above
            raise
        db.commit()


def mark_failed(upload_id: int, message: str) -> None:
    """For the queue, once retries are exhausted: give up with a clear message."""
    with SessionLocal() as db:
        upload = db.get(models.FileMetadata, upload_id)
        if upload is not None and upload.status == models.DataStatus.PROCESSING:
            _fail(upload, message)
            db.commit()


def _fail(upload: models.FileMetadata, message: str) -> None:
    upload.status = models.DataStatus.FAILED
    upload.error_message = message[:1000]


def _extract(db: Session, upload: models.FileMetadata) -> None:
    settings = get_ai_settings()
    if upload.size_bytes > settings.max_image_bytes:
        raise _PermanentError("Image is too large for AI extraction")

    raw = _download(upload.storage_key)
    try:
        image = prepare_image(
            raw,
            max_pixels=settings.max_image_pixels,
            max_edge=settings.max_image_edge_px,
            max_tokens=settings.max_image_tokens,
        )
    except ImageRejectedError as err:
        raise _PermanentError(str(err)) from err

    try:
        result = claude.extract(image)
    except claude.RetryLaterError as err:
        raise ExtractionRetryableError(err.message) from err
    except claude.PermanentExtractionError as err:
        raise _PermanentError(err.message) from err

    found = result.extraction
    columns, rows = tables.normalize(found.table.columns, found.table.rows)
    has_table = found.has_table and bool(columns) and bool(rows)

    if has_table:
        out_key = processed_key(upload.user_id, upload.id)
        try:
            profile = tables.write_table(out_key, columns, rows)
        except duckdb.IOException as err:  # S3 unreachable or erroring: temporary
            raise ExtractionRetryableError("Couldn't save the extracted table") from err
        except duckdb.Error as err:
            logger.exception("Writing extracted table for upload %s failed", upload.id)
            raise _PermanentError("Couldn't save the extracted table") from err
        apply_profile(db, upload, out_key, profile)
        upload.status = models.DataStatus.NEEDS_REVIEW
    else:
        upload.status = models.DataStatus.READY

    # Positions outside the (normalized) table would point at nothing in the UI
    uncertain = [
        {"row": c.row, "column": c.column}
        for c in found.table.uncertain_cells
        if has_table and 0 <= c.row < len(rows) and 0 <= c.column < len(columns)
    ]
    # Replace any earlier extraction (e.g. if an upload is ever re-run on purpose)
    db.execute(
        delete(models.ImageExtraction).where(
            models.ImageExtraction.upload_id == upload.id
        )
    )
    upload_extraction = models.ImageExtraction(
        upload_id=upload.id,
        model=result.model,
        prompt_version=claude.PROMPT_VERSION,
        description=found.description,
        tags=found.tags[:8],
        has_table=has_table,
        low_confidence_cells=uncertain,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        request_id=result.request_id,
        review_status=(
            models.ReviewStatus.PENDING if has_table else models.ReviewStatus.NOT_NEEDED
        ),
    )
    db.add(upload_extraction)


def apply_profile(
    db: Session, upload: models.FileMetadata, key: str, profile: tables.TableProfile
) -> None:
    """Record the Parquet location and column profile, like a CSV upload's."""
    upload.processed_key = key
    upload.row_count = profile.row_count
    # Delete the old columns first: SQLAlchemy inserts new rows before deleting
    # orphans, which would clash with UNIQUE (dataset_id, position)
    upload.columns.clear()
    db.flush()
    upload.columns = [
        models.DatasetColumn(
            position=i, name=c.name, data_type=c.data_type, null_count=c.null_count
        )
        for i, c in enumerate(profile.columns)
    ]


def _download(key: str) -> bytes:
    """The raw upload's bytes, straight from S3."""
    try:
        obj = get_s3_client().get_object(Bucket=get_s3_settings().bucket, Key=key)
        return obj["Body"].read()
    except ClientError as err:
        if err.response.get("Error", {}).get("Code") in ("404", "NoSuchKey"):
            raise _PermanentError("The uploaded file is missing from storage") from err
        raise ExtractionRetryableError("Couldn't read the image from storage") from err
    except BotoCoreError as err:  # network-level: endpoint down, timeout
        raise ExtractionRetryableError("Couldn't read the image from storage") from err

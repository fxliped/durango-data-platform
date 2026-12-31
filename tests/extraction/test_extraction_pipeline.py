"""extract_image end to end: real S3 + DuckDB, fake Claude, test database."""

from collections.abc import Callable

import anthropic
import duckdb
import pytest
from claude_fakes import NO_TABLE, TABLE, FakeClaude, api_error, reply
from sqlalchemy import select
from sqlalchemy.orm import Session

from durango.db import models
from durango.extraction import claude, pipeline, tables
from durango.extraction.schema import CellRef, ExtractedTable, ImageExtraction
from durango.worker import tasks

pytestmark = pytest.mark.integration

EnableAI = Callable[[bool], None]
ImageUploadFactory = Callable[..., models.FileMetadata]


def extraction_of(db: Session, upload_id: int) -> models.ImageExtraction | None:
    return db.scalar(
        select(models.ImageExtraction).where(
            models.ImageExtraction.upload_id == upload_id
        )
    )


def test_disabled_marks_ready_without_calling_claude(
    db: Session,
    user_id: int,
    image_upload: ImageUploadFactory,
    fake_claude: FakeClaude,
    ai_enabled: EnableAI,
) -> None:
    ai_enabled(False)
    upload = image_upload(user_id)
    pipeline.extract_image(upload.id)
    db.refresh(upload)
    assert upload.status == models.DataStatus.READY
    assert fake_claude.calls == []
    assert extraction_of(db, upload.id) is None


def test_table_found_needs_review(
    db: Session,
    user_id: int,
    image_upload: ImageUploadFactory,
    fake_claude: FakeClaude,
    ai_enabled: EnableAI,
) -> None:
    ai_enabled(True)
    fake_claude.outcomes = [reply(TABLE)]
    upload = image_upload(user_id)
    pipeline.extract_image(upload.id)
    db.refresh(upload)

    assert upload.status == models.DataStatus.NEEDS_REVIEW
    assert upload.row_count == 2
    assert upload.processed_key is not None
    assert [(c.name, c.data_type, c.null_count) for c in upload.columns] == [
        ("family", "VARCHAR", 0),
        ("people", "BIGINT", 0),
        ("kits", "BIGINT", 0),
    ]
    assert tables.read_table(upload.processed_key) == (
        ["family", "people", "kits"],
        [["Gómez", "5", "2"], ["Ruiz", "3", "1"]],
    )
    extraction = extraction_of(db, upload.id)
    assert extraction is not None
    assert extraction.has_table
    assert extraction.review_status == models.ReviewStatus.PENDING
    assert extraction.low_confidence_cells == [{"row": 1, "column": 2}]
    assert extraction.prompt_version == claude.PROMPT_VERSION
    assert extraction.request_id == "req_test123"
    assert (extraction.input_tokens, extraction.output_tokens) == (1500, 300)


def test_no_table_is_ready_with_description(
    db: Session,
    user_id: int,
    image_upload: ImageUploadFactory,
    fake_claude: FakeClaude,
    ai_enabled: EnableAI,
) -> None:
    ai_enabled(True)
    fake_claude.outcomes = [reply(NO_TABLE)]
    upload = image_upload(user_id)
    pipeline.extract_image(upload.id)
    db.refresh(upload)
    assert upload.status == models.DataStatus.READY
    assert upload.processed_key is None
    extraction = extraction_of(db, upload.id)
    assert extraction is not None
    assert not extraction.has_table
    assert extraction.tags == ["flooded road", "damaged vehicle"]
    assert extraction.review_status == models.ReviewStatus.NOT_NEEDED


def test_ragged_table_is_normalized_and_bad_flags_dropped(
    db: Session,
    user_id: int,
    image_upload: ImageUploadFactory,
    fake_claude: FakeClaude,
    ai_enabled: EnableAI,
) -> None:
    ai_enabled(True)
    ragged = ImageExtraction(
        description="A form.",
        tags=[],
        has_table=True,
        table=ExtractedTable(
            columns=["name", "name"],
            rows=[["a"], ["b", "c", "d"]],
            uncertain_cells=[CellRef(row=0, column=0), CellRef(row=9, column=0)],
        ),
    )
    fake_claude.outcomes = [reply(ragged)]
    upload = image_upload(user_id)
    pipeline.extract_image(upload.id)
    db.refresh(upload)
    assert [c.name for c in upload.columns] == ["name", "name_2", "column_3"]
    extraction = extraction_of(db, upload.id)
    assert extraction is not None
    assert extraction.low_confidence_cells == [{"row": 0, "column": 0}]


def test_permanent_failure_marks_failed(
    db: Session,
    user_id: int,
    image_upload: ImageUploadFactory,
    fake_claude: FakeClaude,
    ai_enabled: EnableAI,
) -> None:
    ai_enabled(True)
    fake_claude.outcomes = [reply(None, stop_reason="refusal")]
    upload = image_upload(user_id)
    pipeline.extract_image(upload.id)
    db.refresh(upload)
    assert upload.status == models.DataStatus.FAILED
    assert upload.error_message is not None and "declined" in upload.error_message
    assert extraction_of(db, upload.id) is None


def test_retryable_failure_raises_and_stays_processing(
    db: Session,
    user_id: int,
    image_upload: ImageUploadFactory,
    fake_claude: FakeClaude,
    ai_enabled: EnableAI,
) -> None:
    ai_enabled(True)
    fake_claude.outcomes = [
        api_error(anthropic.OverloadedError, 529, "overloaded_error"),
        reply(TABLE),
    ]
    upload = image_upload(user_id)
    with pytest.raises(pipeline.ExtractionRetryableError):
        pipeline.extract_image(upload.id)
    db.refresh(upload)
    assert upload.status == models.DataStatus.PROCESSING

    pipeline.extract_image(upload.id)  # what the queue's retry does
    db.refresh(upload)
    assert upload.status == models.DataStatus.NEEDS_REVIEW


def test_mark_failed_after_retries_run_out(
    db: Session, user_id: int, image_upload: ImageUploadFactory
) -> None:
    upload = image_upload(user_id)
    tasks.mark_failed(upload.id, "The AI service is busy; try again later")
    db.refresh(upload)
    assert upload.status == models.DataStatus.FAILED
    tasks.mark_failed(upload.id, "ignored: already failed")
    db.refresh(upload)
    assert upload.error_message == "The AI service is busy; try again later"


def test_only_processing_images_are_touched(
    db: Session,
    user_id: int,
    image_upload: ImageUploadFactory,
    fake_claude: FakeClaude,
    ai_enabled: EnableAI,
) -> None:
    ai_enabled(True)
    upload = image_upload(user_id)
    upload.status = models.DataStatus.READY
    db.commit()
    pipeline.extract_image(upload.id)  # already done: idempotent no-op
    pipeline.extract_image(999_999_999)  # deleted
    csv_upload = image_upload(user_id)
    csv_upload.content_type = "text/csv"
    db.commit()
    pipeline.extract_image(csv_upload.id)  # not an image
    db.refresh(csv_upload)
    assert csv_upload.status == models.DataStatus.PROCESSING
    assert fake_claude.calls == []


@pytest.mark.parametrize(
    ("body", "upload_to_s3", "size", "match"),
    [
        (b"not an image", True, None, "readable"),
        (None, False, None, "missing from storage"),
        (None, True, 10**9, "too large"),
    ],
    ids=["corrupt", "missing", "oversized"],
)
def test_bad_inputs_fail_without_calling_claude(
    db: Session,
    user_id: int,
    image_upload: ImageUploadFactory,
    fake_claude: FakeClaude,
    ai_enabled: EnableAI,
    body: bytes | None,
    upload_to_s3: bool,
    size: int | None,
    match: str,
) -> None:
    ai_enabled(True)
    upload = image_upload(user_id, body=body, upload_to_s3=upload_to_s3)
    if size is not None:
        upload.size_bytes = size
        db.commit()
    pipeline.extract_image(upload.id)
    db.refresh(upload)
    assert upload.status == models.DataStatus.FAILED
    assert upload.error_message is not None and match in upload.error_message
    assert fake_claude.calls == []


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (duckdb.IOException("S3 down"), models.DataStatus.PROCESSING),
        (duckdb.ConversionException("bad"), models.DataStatus.FAILED),
    ],
)
def test_parquet_write_errors(
    db: Session,
    user_id: int,
    image_upload: ImageUploadFactory,
    fake_claude: FakeClaude,
    ai_enabled: EnableAI,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    status: models.DataStatus,
) -> None:
    ai_enabled(True)
    fake_claude.outcomes = [reply(TABLE)]

    def broken_write(*args: object) -> None:
        raise error

    monkeypatch.setattr(tables, "write_table", broken_write)
    upload = image_upload(user_id)
    if status == models.DataStatus.PROCESSING:
        with pytest.raises(pipeline.ExtractionRetryableError):
            pipeline.extract_image(upload.id)
    else:
        pipeline.extract_image(upload.id)
    db.refresh(upload)
    assert upload.status == status


def test_storage_outage_is_retryable(
    db: Session,
    user_id: int,
    image_upload: ImageUploadFactory,
    ai_enabled: EnableAI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from botocore.exceptions import EndpointConnectionError

    ai_enabled(True)
    upload = image_upload(user_id)

    class DownS3:
        def get_object(self, **kwargs: object) -> None:
            raise EndpointConnectionError(endpoint_url="http://s3")

    monkeypatch.setattr(pipeline, "get_s3_client", lambda: DownS3())
    with pytest.raises(pipeline.ExtractionRetryableError):
        pipeline.extract_image(upload.id)

"""The processing job and its retry rules. No Redis: `task.apply()` runs the job
in-process (retries included) the way a worker would."""

from collections.abc import Callable
from typing import Self

import duckdb
import pytest
from botocore.exceptions import (
    ClientError,
    EndpointConnectionError,
    NoCredentialsError,
    ReadTimeoutError,
)
from celery.exceptions import SoftTimeLimitExceeded
from kombu.exceptions import OperationalError as BrokerError
from sqlalchemy.exc import OperationalError as DbOperationalError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from durango.db import models
from durango.extraction import pipeline
from durango.upload import formats, processing
from durango.worker import app, retry, tasks


def s3_error(code: str, status: int) -> ClientError:
    return ClientError(
        {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}},
        "GetObject",
    )


@pytest.fixture
def upload(db: Session) -> models.FileMetadata:
    """An upload whose file has been checked and is waiting for the worker."""
    user = models.User(auth_subject="sub-w", username="worker", email="w@example.com")
    db.add(user)
    db.flush()
    row = models.FileMetadata(
        user_id=user.id,
        title="cities",
        original_filename="cities.csv",
        content_type="text/csv",
        size_bytes=10,
        storage_key=f"raw/{user.id}/x.csv",
        status=models.DataStatus.PROCESSING,
    )
    db.add(row)
    db.commit()
    return row


def failing(*errors: Exception) -> tuple[Callable[[int], None], list[int]]:
    """A fake process_upload raising `errors` one per call, then succeeding."""
    calls: list[int] = []
    pending = list(errors)

    def run(upload_id: int) -> None:
        calls.append(upload_id)
        if pending:
            raise pending.pop(0)

    return run, calls


# ---- which errors are transient ----
@pytest.mark.parametrize(
    "exc",
    [
        EndpointConnectionError(endpoint_url="http://s3"),
        ReadTimeoutError(endpoint_url="http://s3"),
        s3_error("SlowDown", 503),
        s3_error("Throttling", 400),
        s3_error("Whatever", 500),
        DbOperationalError("SELECT 1", {}, Exception("server closed the connection")),
        duckdb.IOException("IO Error: Could not connect to server"),
    ],
)
def test_transient_errors(exc: Exception) -> None:
    assert retry.is_transient(exc)


@pytest.mark.parametrize(
    "exc",
    [
        s3_error("NoSuchKey", 404),
        s3_error("AccessDenied", 403),
        NoCredentialsError(),
        duckdb.InvalidInputException("Invalid unicode in CSV"),
        duckdb.IOException("No files found that match the pattern"),
        ValueError("a bug"),
    ],
)
def test_permanent_errors(exc: Exception) -> None:
    assert not retry.is_transient(exc)


# ---- the task ----
def test_runs_processing(monkeypatch: pytest.MonkeyPatch) -> None:
    run, calls = failing()
    monkeypatch.setattr(processing, "process_upload", run)
    assert tasks.process_upload_task.apply(args=(7,)).successful()
    assert calls == [7]


def test_transient_error_is_retried(
    monkeypatch: pytest.MonkeyPatch, db: Session, upload: models.FileMetadata
) -> None:
    run, calls = failing(EndpointConnectionError(endpoint_url="http://s3"))
    monkeypatch.setattr(processing, "process_upload", run)
    tasks.process_upload_task.apply(args=(upload.id,))
    assert calls == [upload.id, upload.id]  # failed once, then succeeded
    db.refresh(upload)
    assert upload.status == models.DataStatus.PROCESSING  # not marked failed


def test_gives_up_after_max_retries_and_marks_failed(
    monkeypatch: pytest.MonkeyPatch, db: Session, upload: models.FileMetadata
) -> None:
    errors = [s3_error("SlowDown", 503) for _ in range(10)]
    run, calls = failing(*errors)
    monkeypatch.setattr(processing, "process_upload", run)
    result = tasks.process_upload_task.apply(args=(upload.id,))
    assert result.failed()
    assert len(calls) == tasks.process_upload_task.max_retries + 1
    db.refresh(upload)
    assert upload.status == models.DataStatus.FAILED
    assert upload.error_message == tasks.FAILED_MESSAGE


def test_permanent_error_is_not_retried(
    monkeypatch: pytest.MonkeyPatch, db: Session, upload: models.FileMetadata
) -> None:
    run, calls = failing(s3_error("NoSuchKey", 404))
    monkeypatch.setattr(processing, "process_upload", run)
    assert tasks.process_upload_task.apply(args=(upload.id,)).failed()
    assert calls == [upload.id]
    db.refresh(upload)
    assert upload.status == models.DataStatus.FAILED


def test_soft_time_limit_marks_failed(
    monkeypatch: pytest.MonkeyPatch, db: Session, upload: models.FileMetadata
) -> None:
    run, calls = failing(SoftTimeLimitExceeded())
    monkeypatch.setattr(processing, "process_upload", run)
    assert tasks.process_upload_task.apply(args=(upload.id,)).failed()
    assert calls == [upload.id]
    db.refresh(upload)
    assert upload.error_message == tasks.TIMEOUT_MESSAGE


def test_mark_failed_keeps_a_finished_result(
    db: Session, upload: models.FileMetadata
) -> None:
    upload.status = models.DataStatus.READY
    db.commit()
    tasks.mark_failed(upload.id, "late failure")
    db.refresh(upload)
    assert upload.status == models.DataStatus.READY


def test_mark_failed_survives_db_outage(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def db_down() -> Session:
        raise SQLAlchemyError("connection refused")

    monkeypatch.setattr(tasks, "SessionLocal", db_down)
    tasks.mark_failed(1, "x")  # logs instead of raising
    assert "Couldn't mark upload 1 as failed" in caplog.text


def test_processing_lets_transient_duckdb_errors_reach_the_worker(
    monkeypatch: pytest.MonkeyPatch, db: Session, upload: models.FileMetadata
) -> None:
    def s3_down() -> duckdb.DuckDBPyConnection:
        raise duckdb.IOException("IO Error: Could not connect to server")

    monkeypatch.setattr(processing, "connect_duckdb", s3_down)
    with pytest.raises(duckdb.IOException):
        processing.process_upload(upload.id)
    db.refresh(upload)
    assert upload.status == models.DataStatus.PROCESSING  # so a retry picks it up


# ---- queueing ----
def test_enqueue_sends_the_upload_id(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[int, ...]] = []
    monkeypatch.setattr(
        tasks.process_upload_task, "apply_async", lambda args: sent.append(args)
    )
    tasks.enqueue_processing(42)
    assert sent == [(42,)]


def test_enqueue_when_broker_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    def broker_down(args: tuple[int, ...]) -> None:
        raise BrokerError("Error 61 connecting to localhost:6379")

    monkeypatch.setattr(tasks.process_upload_task, "apply_async", broker_down)
    with pytest.raises(tasks.QueueUnavailable):
        tasks.enqueue_processing(42)


def test_worker_start_installs_every_duckdb_extension(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Jobs only LOAD extensions, so the worker must INSTALL all of them up front."""
    installed: list[str] = []

    class FakeConnection:
        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def install_extension(self, name: str) -> None:
            installed.append(name)

    monkeypatch.setattr(processing.duckdb, "connect", FakeConnection)
    app._install_duckdb_extensions()
    needed = {"httpfs"} | {ext for fmt in formats.FORMATS for ext in fmt.extensions}
    assert set(installed) == needed


# ---- the image task ----
def test_image_task_retries_ai_errors_then_gives_up_with_ai_message(
    monkeypatch: pytest.MonkeyPatch, db: Session, upload: models.FileMetadata
) -> None:
    errors = [pipeline.ExtractionRetryableError("overloaded") for _ in range(10)]
    run, calls = failing(*errors)
    monkeypatch.setattr(pipeline, "extract_image", run)
    assert tasks.extract_image_task.apply(args=(upload.id,)).failed()
    assert len(calls) == tasks.extract_image_task.max_retries + 1
    db.refresh(upload)
    assert upload.status == models.DataStatus.FAILED
    assert upload.error_message == tasks.AI_UNAVAILABLE_MESSAGE


def test_image_task_bug_is_not_blamed_on_the_ai(
    monkeypatch: pytest.MonkeyPatch, db: Session, upload: models.FileMetadata
) -> None:
    run, calls = failing(KeyError("bug"))
    monkeypatch.setattr(pipeline, "extract_image", run)
    assert tasks.extract_image_task.apply(args=(upload.id,)).failed()
    assert calls == [upload.id]
    db.refresh(upload)
    assert upload.error_message == tasks.FAILED_MESSAGE


def test_image_task_goes_to_the_images_queue() -> None:
    route = app.app.amqp.router.route({}, tasks.extract_image_task.name)
    assert route["queue"].name == app.IMAGES_QUEUE


def test_enqueue_image_extraction(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[int, ...]] = []
    monkeypatch.setattr(
        tasks.extract_image_task, "apply_async", lambda args: sent.append(args)
    )
    tasks.enqueue_image_extraction(7)
    assert sent == [(7,)]

    def broker_down(args: tuple[int, ...]) -> None:
        raise BrokerError("Error 61 connecting to localhost:6379")

    monkeypatch.setattr(tasks.extract_image_task, "apply_async", broker_down)
    with pytest.raises(tasks.QueueUnavailable):
        tasks.enqueue_image_extraction(7)


def test_slow_jobs_are_not_delivered_twice() -> None:
    conf = app.app.conf
    visibility_timeout = conf.broker_transport_options["visibility_timeout"]
    longest_job = conf.task_time_limit
    longest_wait = tasks.BACKOFF_MAX_SECONDS
    assert visibility_timeout > longest_job + longest_wait

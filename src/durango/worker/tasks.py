"""Background jobs.

Tasks take IDs, not objects: messages are JSON, and the worker must read the latest
row from Postgres anyway. Task names are explicit (`durango.<area>.<action>`) so
renaming a Python function doesn't orphan jobs already waiting in Redis.
"""

import logging
from collections.abc import Callable
from typing import Any, NoReturn

from celery import Task
from celery.exceptions import SoftTimeLimitExceeded
from celery.utils.time import get_exponential_backoff_interval
from kombu.exceptions import OperationalError as BrokerError
from sqlalchemy.exc import SQLAlchemyError

from durango.config import get_queue_settings
from durango.db import models
from durango.db.database import SessionLocal
from durango.upload import processing
from durango.worker import retry
from durango.worker.app import app

logger = logging.getLogger(__name__)

# Retry waits grow 2^n * 5 s (5, 10, 20, 40, ...) capped at 10 min. Full jitter picks a
# random wait up to that, so many failed jobs don't all retry at the same instant.
BACKOFF_SECONDS = 5
BACKOFF_MAX_SECONDS = 10 * 60

FAILED_MESSAGE = "Processing failed because of a server problem. Please upload again."
TIMEOUT_MESSAGE = "Processing took too long. Try a smaller file."


class QueueUnavailable(Exception):
    """The job couldn't be queued (Redis unreachable). Safe to try again later."""


def mark_failed(upload_id: int, message: str) -> None:
    """Tell the user processing gave up, so the upload isn't stuck in PROCESSING."""
    try:
        with SessionLocal() as db:
            upload = db.get(models.FileMetadata, upload_id)
            # only PROCESSING: never overwrite a result another run already saved
            if upload is not None and upload.status == models.DataStatus.PROCESSING:
                upload.status = models.DataStatus.FAILED
                upload.error_message = message
                db.commit()
    except SQLAlchemyError:
        # Postgres is down too; the stuck-upload cleanup job will catch this row.
        logger.exception("Couldn't mark upload %s as failed", upload_id)


class UploadTask(Task):  # type: ignore[type-arg]
    """Base for jobs whose first argument is an upload ID."""

    def on_failure(
        self,
        exc: Exception,
        task_id: str,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        einfo: Any,
    ) -> None:
        # Called once the job has finally failed (not on each retry), for any error:
        # bad data, a bug, retries used up, or the soft time limit.
        message = (
            TIMEOUT_MESSAGE
            if isinstance(exc, SoftTimeLimitExceeded)
            else FAILED_MESSAGE
        )
        mark_failed(args[0], message)

    def run_retrying(self, job: Callable[[int], None], upload_id: int) -> None:
        """Run `job(upload_id)`; retry only transient S3/DB/network errors, with backoff.

        Shared by every upload job, so they all follow the same retry policy.
        """
        try:
            job(upload_id)
        except retry.CANDIDATES as exc:
            if not retry.is_transient(exc):
                raise  # bad data or a real bug: retrying would fail the same way
            self._retry_later(upload_id, exc)

    def _retry_later(self, upload_id: int, exc: Exception) -> NoReturn:
        countdown = get_exponential_backoff_interval(
            factor=BACKOFF_SECONDS,
            retries=self.request.retries,
            maximum=BACKOFF_MAX_SECONDS,
            full_jitter=True,
        )
        logger.warning("Upload %s: transient error, retrying: %s", upload_id, exc)
        # Once max_retries is reached, retry() re-raises `exc` and on_failure runs.
        raise self.retry(exc=exc, countdown=countdown) from exc


@app.task(
    bind=True,
    base=UploadTask,
    name="durango.uploads.process",
    max_retries=get_queue_settings().max_retries,
)
def process_upload_task(self: UploadTask, upload_id: int) -> None:
    """Profile an upload (table -> Parquet). Retries only transient errors."""
    self.run_retrying(processing.process_upload, upload_id)


# Image extraction plugs in here as a second task with the same base class, so it
# gets the same retry policy and the same "mark FAILED when it finally gives up":
#
#     @app.task(bind=True, base=UploadTask, name="durango.uploads.extract_image",
#               max_retries=get_queue_settings().max_retries)
#     def extract_image_task(self: UploadTask, upload_id: int) -> None:
#         self.run_retrying(images.extract_image, upload_id)
#
# Its own task (not more work inside durango.uploads.process) so it can get its own
# queue, time limits and rate limit (vision API calls are slow and metered) without
# holding up table jobs. See processing._process_image for how it gets queued.


def enqueue_processing(upload_id: int) -> None:
    """Queue the processing job. Call only AFTER committing the upload row: otherwise
    a fast worker can load it before the commit and see the old status.

    Raises QueueUnavailable if Redis can't be reached.
    """
    try:
        process_upload_task.apply_async(args=(upload_id,))
    except BrokerError as err:
        raise QueueUnavailable("The job queue is unavailable") from err

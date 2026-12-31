"""The Celery app. The API puts jobs on a Redis queue; separate worker processes run them.

Why not FastAPI's BackgroundTasks: those run inside the API process, so a restart or
deploy loses every job in flight, and heavy DuckDB work competes with requests.

Run a worker: `make worker`. Docs: https://docs.celeryq.dev/en/stable/userguide/configuration.html
"""

from typing import Any

from celery import Celery
from celery.signals import worker_init, worker_process_init

from durango.config import get_queue_settings
from durango.db.database import engine
from durango.upload.processing import install_duckdb_extensions

queue = get_queue_settings()

# Image jobs get their own queue: slow, metered AI calls never hold up table jobs,
# and a deployment can run a separate worker for them (`--queues=images`).
IMAGES_QUEUE = "images"

app = Celery("durango", broker=queue.broker_url, include=["durango.worker.tasks"])
app.conf.update(
    # JSON only: pickle would let anyone who can write to Redis run code in the worker.
    # It also forces tasks to take plain IDs, not ORM objects (the worker reloads rows).
    task_serializer="json",
    accept_content=["json"],
    # Job status lives in Postgres (upload.status), so no result backend is needed.
    task_ignore_result=True,
    # Acknowledge a job only after it finishes, not when a worker picks it up: if the
    # worker crashes mid-job, Redis hands the job to another worker instead of losing
    # it. Jobs must therefore be safe to run twice (process_upload checks the status).
    task_acks_late=True,
    # ...and if the worker process is killed (OOM, kill -9), requeue the job too.
    task_reject_on_worker_lost=True,
    # Each worker process reserves one job at a time. Our jobs are long, so prefetching
    # more would leave them waiting behind a busy process while others sit idle.
    worker_prefetch_multiplier=1,
    # Soft limit: raises SoftTimeLimitExceeded inside the job so it can mark the upload
    # failed. Hard limit: kills the process (e.g. stuck inside DuckDB's C++ code).
    task_soft_time_limit=queue.soft_time_limit_seconds,
    task_time_limit=queue.time_limit_seconds,
    # Recycle each worker process after some jobs, so memory DuckDB holds is returned.
    worker_max_tasks_per_child=50,
    # With acks_late, Redis re-delivers a job not acknowledged within this window. It
    # must exceed the longest job plus the longest retry countdown, or a slow job runs
    # twice. 1 h >> 12 min hard limit + 10 min max backoff.
    broker_transport_options={
        "visibility_timeout": 60 * 60,
        "socket_connect_timeout": 3,
    },
    # When Redis is down, fail the API request fast (then return 503) instead of
    # retrying the publish for a long time while the user waits.
    task_publish_retry_policy={
        "max_retries": 2,
        "interval_start": 0,
        "interval_step": 0.5,
        "interval_max": 1,
    },
    # Workers keep retrying to reach Redis at startup (e.g. compose starts them together)
    broker_connection_retry_on_startup=True,
    # Image jobs (AI calls) go to their own queue; everything else to "celery"
    task_routes={"durango.uploads.extract_image": {"queue": IMAGES_QUEUE}},
    timezone="UTC",
    enable_utc=True,
)


@worker_init.connect
def _install_duckdb_extensions(**_: Any) -> None:
    """Once per worker start, in the parent process (children share the files on disk).

    So no job downloads an extension mid-run. Already installed = no network needed.
    """
    install_duckdb_extensions()


@worker_process_init.connect
def _fresh_db_pool(**_: Any) -> None:
    """Each prefork child gets its own Postgres connections.

    The parent imported `engine` before forking; sharing its pooled sockets across
    processes corrupts them. https://docs.sqlalchemy.org/en/20/core/pooling.html#using-connection-pools-with-multiprocessing-or-os-fork
    """
    engine.dispose(close=False)

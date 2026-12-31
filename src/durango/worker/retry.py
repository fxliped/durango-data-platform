"""Which errors are worth retrying.

Transient = the service was briefly unreachable, slow or overloaded; the same job can
succeed a minute later. Everything else (bad data, missing file, wrong credentials,
a bug) fails the same way every time, so retrying only delays telling the user.

Kept free of Celery imports so `durango.upload.processing` can use it too.
"""

import duckdb
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectionClosedError,
    ReadTimeoutError,
)
from botocore.exceptions import ConnectionError as BotoConnectionError
from sqlalchemy.exc import OperationalError as DbOperationalError


class TransientError(Exception):
    """Raised by our own code for "temporary, run the job again later" (e.g. the AI
    service is overloaded, the queue is briefly down). Always retried."""


# The exception types that *might* be transient; `is_transient` decides per error.
CANDIDATES: tuple[type[Exception], ...] = (
    TransientError,
    BotoCoreError,
    ClientError,
    DbOperationalError,
    duckdb.Error,
)

# S3 error codes that mean "slow down" or "try again"
# https://docs.aws.amazon.com/AmazonS3/latest/API/ErrorResponses.html
TRANSIENT_S3_CODES = {
    "InternalError",
    "RequestTimeout",
    "ServiceUnavailable",
    "SlowDown",
    "Throttling",
    "ThrottlingException",
}

# DuckDB reports "couldn't reach S3" as a plain IOException with no status code,
# so the message is the only signal.
TRANSIENT_DUCKDB_MESSAGES = ("could not connect", "timed out", "timeout")


def _is_retryable_status(status: int | None) -> bool:
    return status is not None and (status == 429 or status >= 500)


def is_transient(exc: BaseException) -> bool:
    """True if retrying the same job later could succeed."""
    match exc:
        # our own code already decided (AI rate limit/overload, queue down, ...)
        case TransientError():
            return True
        # network trouble talking to S3 (boto3)
        case BotoConnectionError() | ReadTimeoutError() | ConnectionClosedError():
            return True
        case ClientError():
            error = exc.response.get("Error", {})
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            return error.get("Code") in TRANSIENT_S3_CODES or _is_retryable_status(
                status
            )
        # Postgres unreachable, restarting, or dropped the connection
        case DbOperationalError():
            return True
        # DuckDB reading/writing S3 (httpfs): 429/5xx, or S3 unreachable
        case duckdb.HTTPException():
            return _is_retryable_status(getattr(exc, "status_code", None))
        case duckdb.IOException():
            message = str(exc).lower()
            return any(text in message for text in TRANSIENT_DUCKDB_MESSAGES)
        case _:
            return False

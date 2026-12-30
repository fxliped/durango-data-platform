"""File/Object storage for uploads. Single module that communicates with S3 directly"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from durango.config import get_s3_settings

# why not just import S3 client straight away?
if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

MAX_UPLOAD_BYTES = 250 * 1024 * 1024  # 250 MB max size for a file
PRESIGN_EXPIRES_SECONDS = 15 * 60  # 15 minutes until presigned URL expires


# What does this do?
@dataclass(frozen=True)
class StoredObject:
    size_bytes: int
    content_type: str


# why an lru cache here?
# why is it important to get the S3 client? is it bc we need to get it everytime a user wants to upload?
@lru_cache
def get_s3_client() -> S3Client:
    s = get_s3_settings()  # creating an S3 client with most recently used S3 settings
    return boto3.client(
        "s3",
        endpoint_url=s.endpoint_url,
        region_name=s.region,
        aws_access_key_id=s.access_key_id.get_secret_value(),
        aws_secret_access_key=s.secret_access_key.get_secret_value(),
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path" if s.endpoint_url else "auto"},
        ),
    )


# Why do we need this, and what does eveything mean in the return statement
# Why do we need a suffix, and is this generated as unique each time?
def raw_key(user_id: int, suffix: str) -> str:
    """Where an original upload lives. Random name: never trust user filenames."""
    return f"raw/{user_id}/{uuid.uuid4().hex}{suffix}"


def processed_key(user_id: int, upload_id: int) -> str:
    """Where the analytics-ready Parquet copy lives."""
    return f"processed/{user_id}/{upload_id}.parquet"


# what is a 'uri'?
def s3_uri(key: str) -> str:
    return f"s3://{get_s3_settings().bucket}/{key}"


# What does this return?
def presigned_upload(key: str, content_type: str) -> dict[str, Any]:
    """Let a client POST one file straight to S3. S3 itself enforces the rules below."""
    return get_s3_client().generate_presigned_post(
        Bucket=get_s3_settings().bucket,
        Key=key,
        Fields={"Content-Type": content_type},
        # security core ensuring conditions are adhered to
        Conditions=[
            {"Content-Type": content_type},
            ["content-length-range", 1, MAX_UPLOAD_BYTES],
        ],
        ExpiresIn=PRESIGN_EXPIRES_SECONDS,
    )


# Link to download the stored file
def presigned_download(key: str, filename: str) -> str:
    """Short-lived link to download a private object, with its original filename."""
    return get_s3_client().generate_presigned_url(
        "get_object",
        Params={
            "Bucket": get_s3_settings().bucket,
            "Key": key,
            "ResponseContentDisposition": f"attachment; filename*=UTF-8''{quote(filename)}",
        },
        ExpiresIn=PRESIGN_EXPIRES_SECONDS,
    )


def stat(key: str) -> StoredObject | None:
    """Size and type of an object, or None if it doesn't exist."""
    try:
        head = get_s3_client().head_object(Bucket=get_s3_settings().bucket, Key=key)
    except ClientError as err:
        if err.response.get("Error", {}).get("Code") in ("404", "NoSuchKey"):
            return None
        raise
    return StoredObject(
        size_bytes=head["ContentLength"], content_type=head["ContentType"]
    )


def read_head(key: str, size: int) -> bytes:
    """The first `size` bytes of an object (a ranged GET: the rest never downloads)."""
    obj = get_s3_client().get_object(
        Bucket=get_s3_settings().bucket, Key=key, Range=f"bytes=0-{size - 1}"
    )
    return obj["Body"].read()


def delete(key: str) -> None:
    get_s3_client().delete_object(Bucket=get_s3_settings().bucket, Key=key)

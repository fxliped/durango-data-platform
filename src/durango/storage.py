"""File storage for uploads. A base for local storage, and a base for S3 storage (long term solution)"""

import uuid
from pathlib import Path
from typing import BinaryIO

import boto3
from botocore.exceptions import ClientError

UPLOAD_DIR = Path(__file__).resolve().parents[2] / "uploads"
CHUNK_SIZE = 1024 * 1024  # stream uploads in chunks
MAX_UPLOAD_BYTES = 250 * 1024 * 1024  # 250 MB max size for a file


class FileTooLargeError(Exception):
    pass


def save_upload(src: BinaryIO, user_id: int, suffix: str) -> tuple[str, int]:
    """Stream `src` to storage. Returns (storage_key, size_in_bytes)."""
    key = f"{user_id}/{uuid.uuid4().hex}{suffix}"
    dest = UPLOAD_DIR / key
    dest.parent.mkdir(parents=True, exist_ok=True)

    size = 0
    try:
        # opens a file for writing in binary mode
        with dest.open("wb") as out:
            while chunk := src.read(CHUNK_SIZE):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise FileTooLargeError
                out.write(chunk)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    return key, size


# uploading the file passed in, into S3 bucket for the user
# multipart uploads and parallel chunking is already taken care of (for files > 8 mb)
def upload_local_file(file_path: str, bucket: str, object_key: str) -> bool:
    # should we add the user (bucket per user), save by uuid
    # could also pass in 'suffix' like above
    s3_client = boto3.client("s3")
    try:
        s3_client.upload_file(file_path, bucket, object_key)
    except ClientError:
        # logging.error(f"Upload failed: {e}")
        return False
    return True

# import uuid
from pathlib import Path

# from typing import BinaryIO

UPLOAD_DIR = Path(__file__).resolve().parents[2] / "uploads"
CHUNK_SIZE = 1024 * 1024
MAX_UPLOAD_BYTES = 100 * 1024 * 1024


class FileTooLargeError(Exception):
    pass

"""Process for uploading files, from presign/initialization -> client uploads -> background processing"""

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, status

from durango.api.deps import DbSession
from durango.db import models
from durango.db.schemas import (
    DatasetDetail,
    DatasetPreview,
    DataUploadRead,
    DownloadUrl,
    PresignedPost,
    UploadInit,
    UploadInitResponse,
)
from durango.upload import analytics, storage
from durango.upload.processing import process_upload

router = APIRouter(prefix="/api/uploads", tags=["uploads"])

ALLOWED_TYPES = {
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


# why do we have separate functions for initializing uploads and completing an upload
def _get_upload(db: DbSession, upload_id: int) -> models.FileMetadata:
    # What exactly does this db.get do?
    upload = db.get(models.FileMetadata, upload_id)
    if upload is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Upload not found"
        )
    return upload


# why is this decorator now different from what we have in main.py?
@router.post("", response_model=UploadInitResponse, status_code=status.HTTP_201_CREATED)
def init_upload(body: UploadInit, db: DbSession) -> UploadInitResponse:
    """First step: record the upload as PENDING and hand back a presigned S3 POST."""
    if db.get(models.User, body.user_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )
    if (
        body.workspace_id is not None
        and db.get(models.Workspace, body.workspace_id) is None
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found"
        )

    # why do we need the "suffix", and what does this suffix method do?
    suffix = Path(body.filename).suffix.lower()
    content_type = ALLOWED_TYPES.get(suffix)
    if content_type is None:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Supported file types: {', '.join(sorted(ALLOWED_TYPES))}",
        )

    upload = models.FileMetadata(
        user_id=body.user_id,
        workspace_id=body.workspace_id,
        title=body.title or Path(body.filename).stem,
        description=body.description,
        original_filename=body.filename,
        content_type=content_type,
        size_bytes=body.size_bytes,
        storage_key=storage.raw_key(body.user_id, suffix),
        status=models.DataStatus.PENDING,
    )
    db.add(upload)
    db.commit()
    db.refresh(upload)

    post = storage.presigned_upload(upload.storage_key, content_type)
    return UploadInitResponse(
        # what is this model_validate function?
        upload=DataUploadRead.model_validate(upload),
        presigned=PresignedPost(
            url=post["url"],
            fields=post["fields"],
            expires_in=storage.PRESIGN_EXPIRES_SECONDS,
        ),
    )


# what is this decorator, and why is this the right response model?
@router.post("/{upload_id}/complete", response_model=DataUploadRead)
def complete_upload(
    upload_id: int, db: DbSession, background: BackgroundTasks
) -> models.FileMetadata:
    """Step 3: client says the upload is complete, so we verify with S3."""
    upload = _get_upload(db, upload_id)
    if upload.status != models.DataStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Upload is already {upload.status}",
        )

    obj = storage.stat(upload.storage_key)
    if obj is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Upload is already {upload.status}",
        )
    if obj.size_bytes != upload.size_bytes or obj.content_type != upload.content_type:
        storage.delete(upload.storage_key)
        upload.status = models.DataStatus.FAILED
        upload.error_message = "Uploaded file does not match what was declared"
        # what are we committing here?
        db.commit()
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail=upload.error_message
        )

    upload.status = models.DataStatus.PROCESSING
    db.commit()
    db.refresh(upload)  # why do we now need the db.refresh?
    background.add_task(process_upload, upload.id)
    return upload


@router.get("/{upload_id}", response_model=DatasetDetail)
def get_upload(upload_id: int, db: DbSession) -> models.FileMetadata:
    return _get_upload(db, upload_id)


@router.get("/{upload_id}/download", response_model=DownloadUrl)
def download_upload(upload_id: int, db: DbSession) -> DownloadUrl:
    upload = _get_upload(db, upload_id)
    if upload.status in (models.DataStatus.PENDING, models.DataStatus.FAILED):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Upload is {upload.status}")
    url = storage.presigned_download(upload.storage_key, upload.original_filename)
    return DownloadUrl(url=url, expires_in=storage.PRESIGN_EXPIRES_SECONDS)


# adding new route
@router.get("/{upload_id}/preview", response_model=DatasetPreview)
def preview_upload(
    upload_id: int,
    db: DbSession,
    # what does this "Query" do, what is ge and le
    limit: Annotated[int, Query(ge=1, le=analytics.MAX_PREVIEW_ROWS)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DatasetPreview:
    """A preview of rows from the processed Parquet file."""
    upload = _get_upload(db, upload_id)
    if upload.status != models.DataStatus.READY or upload.processed_key is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail=f"Upload is {upload.status}, not ready"
        )
    columns, rows = analytics.preview(upload.processed_key, limit, offset)
    return DatasetPreview(
        columns=columns,
        rows=rows,
        offset=offset,
        limit=limit,
        total_rows=upload.row_count,
    )

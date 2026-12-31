"""Process for uploading files, from presign/initialization -> client uploads -> background processing"""

from pathlib import Path
from typing import Annotated, NoReturn

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select, update

from durango.api.auth import CurrentUser
from durango.api.deps import DbSession
from durango.api.workspaces import get_membership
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
from durango.upload import analytics, formats, storage
from durango.worker.tasks import QueueUnavailable, enqueue_processing

router = APIRouter(prefix="/api/uploads", tags=["uploads"])

CAN_UPLOAD = {models.WorkspaceRole.OWNER, models.WorkspaceRole.EDITOR}


def _get_upload(
    db: DbSession, upload_id: int, user: models.User, *, uploader_only: bool = False
) -> models.FileMetadata:
    """The upload, if this user may see it: they uploaded it, or it's in a
    workspace they belong to. Otherwise 404 (don't reveal that it exists)."""
    upload = db.get(models.FileMetadata, upload_id)
    if upload is not None:
        if upload.user_id == user.id:
            return upload
        if not uploader_only and upload.workspace_id is not None:
            member = db.get(models.WorkspaceMember, (upload.workspace_id, user.id))
            if member is not None:
                return upload
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND, detail="Upload not found"
    )


def _reject(db: DbSession, upload: models.FileMetadata, message: str) -> NoReturn:
    """Fail the upload for good: delete the object so nothing ever reads it."""
    storage.delete(upload.storage_key)
    upload.status = models.DataStatus.FAILED
    upload.error_message = message
    db.commit()  # saves the FAILED status + message before the error response
    raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=message)


def _claim_for_processing(db: DbSession, upload: models.FileMetadata) -> None:
    """Move the upload PENDING -> PROCESSING, or 409 if another request got there first.

    Two `complete` calls at once (a double click, a client retry) can both pass the
    status check above, and both would queue a job. So the transition is one atomic
    compare-and-set: `UPDATE ... SET status = 'processing' WHERE id = :id AND status =
    'pending'`. Postgres row-locks the row for the UPDATE; the second request waits,
    re-checks the WHERE against the committed row, matches nothing and gets 409.

    Why not `SELECT ... FOR UPDATE`: the lock would have to be taken before the S3
    calls (stat + magic bytes) and held across that network I/O. The conditional
    UPDATE holds the row lock only for the UPDATE itself, until the commit right after.
    https://www.postgresql.org/docs/current/transaction-iso.html#XACT-READ-COMMITTED
    """
    claimed = db.scalar(
        update(models.FileMetadata)
        .where(
            models.FileMetadata.id == upload.id,
            models.FileMetadata.status == models.DataStatus.PENDING,
        )
        .values(status=models.DataStatus.PROCESSING)
        .returning(models.FileMetadata.id)
        # we reload the row below instead of letting the ORM guess its new state
        .execution_options(synchronize_session=False)
    )
    if claimed is None:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Upload is already being processed",
        )
    db.refresh(upload)


@router.get("", response_model=list[DataUploadRead])
def list_uploads(
    db: DbSession, user: CurrentUser, workspace_id: int | None = None
) -> list[models.FileMetadata]:
    """Without `workspace_id`: your uploads. With it: everything in that workspace."""
    statement = select(models.FileMetadata).order_by(
        models.FileMetadata.created_at.desc()
    )
    if workspace_id is None:
        statement = statement.where(models.FileMetadata.user_id == user.id)
    else:
        get_membership(db, workspace_id, user)
        statement = statement.where(models.FileMetadata.workspace_id == workspace_id)
    return list(db.scalars(statement))


# why is this decorator now different from what we have in main.py?
@router.post("", response_model=UploadInitResponse, status_code=status.HTTP_201_CREATED)
def init_upload(
    body: UploadInit, db: DbSession, user: CurrentUser
) -> UploadInitResponse:
    """First step: record the upload as PENDING and hand back a presigned S3 POST."""
    if body.workspace_id is not None:
        member = get_membership(db, body.workspace_id, user)
        if member.role not in CAN_UPLOAD:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, detail="Viewers can't upload to a workspace"
            )

    # The suffix decides the format (and its content type); it is kept on the
    # storage key so processing knows how to read the file. Can be double: ".csv.gz"
    suffix = formats.match_suffix(body.filename)
    if suffix is None:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Supported file types: {', '.join(sorted(formats.BY_SUFFIX))}",
        )
    content_type = formats.BY_SUFFIX[suffix].content_type
    name = Path(body.filename).name

    upload = models.FileMetadata(
        user_id=user.id,
        workspace_id=body.workspace_id,
        title=body.title or name[: -len(suffix)] or name,
        description=body.description,
        original_filename=body.filename,
        content_type=content_type,
        size_bytes=body.size_bytes,
        storage_key=storage.raw_key(user.id, suffix),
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
    upload_id: int, db: DbSession, user: CurrentUser
) -> models.FileMetadata:
    """Step 3: client says the upload is complete, so we verify with S3."""
    upload = _get_upload(db, upload_id, user, uploader_only=True)
    if upload.status != models.DataStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Upload is already {upload.status}",
        )

    obj = storage.stat(upload.storage_key)
    if obj is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The file hasn't reached storage yet",
        )
    if obj.size_bytes != upload.size_bytes or obj.content_type != upload.content_type:
        _reject(db, upload, "Uploaded file does not match what was declared")
    fmt = formats.for_filename(upload.storage_key)
    if fmt is None:
        _reject(db, upload, "Unsupported file type")
    if not formats.stored_content_matches(fmt, upload.storage_key):
        _reject(db, upload, f"This file's contents are not a valid {fmt.label} file")

    _claim_for_processing(db, upload)
    db.commit()  # commit BEFORE queueing, so the worker sees PROCESSING
    try:
        enqueue_processing(upload.id)
    except QueueUnavailable:
        # Put it back to PENDING so the client can simply call `complete` again
        upload.status = models.DataStatus.PENDING
        db.commit()
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Processing is unavailable right now. Try completing again shortly.",
        ) from None
    db.refresh(upload)  # why do we now need the db.refresh?
    return upload


@router.get("/{upload_id}", response_model=DatasetDetail)
def get_upload(upload_id: int, db: DbSession, user: CurrentUser) -> models.FileMetadata:
    return _get_upload(db, upload_id, user)


@router.get("/{upload_id}/download", response_model=DownloadUrl)
def download_upload(upload_id: int, db: DbSession, user: CurrentUser) -> DownloadUrl:
    upload = _get_upload(db, upload_id, user)
    if upload.status in (models.DataStatus.PENDING, models.DataStatus.FAILED):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Upload is {upload.status}")
    url = storage.presigned_download(upload.storage_key, upload.original_filename)
    return DownloadUrl(url=url, expires_in=storage.PRESIGN_EXPIRES_SECONDS)


# adding new route
@router.get("/{upload_id}/preview", response_model=DatasetPreview)
def preview_upload(
    upload_id: int,
    db: DbSession,
    user: CurrentUser,
    # what does this "Query" do, what is ge and le
    limit: Annotated[int, Query(ge=1, le=analytics.MAX_PREVIEW_ROWS)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DatasetPreview:
    """A preview of rows from the processed Parquet file."""
    upload = _get_upload(db, upload_id, user)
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

"""Human review of what AI read from an image: look, correct, approve.

AI transcription of field forms is good but not perfect, and a wrong number can
mean a family misses an aid kit. So a table read from an image stays NEEDS_REVIEW
(not usable as data: no preview, no queries) until a person approves it.
"""

from datetime import UTC, datetime

import duckdb
from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from durango.api.auth import CurrentUser
from durango.api.deps import DbSession
from durango.api.uploads import CAN_UPLOAD, _get_upload
from durango.db import models
from durango.db.schemas import CellPosition, ExtractionRead, ExtractionUpdate
from durango.extraction import tables
from durango.extraction.pipeline import apply_profile

router = APIRouter(prefix="/api/uploads", tags=["extractions"])


def _get_extraction(
    db: DbSession, upload: models.FileMetadata
) -> models.ImageExtraction:
    extraction = db.scalar(
        select(models.ImageExtraction).where(
            models.ImageExtraction.upload_id == upload.id
        )
    )
    if extraction is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="No AI extraction")
    return extraction


def _check_can_review(
    db: DbSession, upload: models.FileMetadata, user: models.User
) -> None:
    """Who may correct or approve: the uploader, or workspace owners and editors.

    `_get_upload` already turned non-members away with a 404; here, viewers get a
    403 (they can see the upload, so its existence is no secret to them).
    """
    if upload.user_id == user.id:
        return
    member = (
        db.get(models.WorkspaceMember, (upload.workspace_id, user.id))
        if upload.workspace_id is not None
        else None
    )
    if member is None or member.role not in CAN_UPLOAD:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, detail="Viewers can't review extractions"
        )


def _check_needs_review(upload: models.FileMetadata) -> None:
    if upload.status != models.DataStatus.NEEDS_REVIEW:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"Upload is {upload.status}, not waiting for review",
        )


def _read(
    upload: models.FileMetadata, extraction: models.ImageExtraction
) -> ExtractionRead:
    columns: list[str] = []
    rows: list[list[str]] = []
    if extraction.has_table and upload.processed_key is not None:
        columns, rows = tables.read_table(upload.processed_key)
    return ExtractionRead(
        upload_id=upload.id,
        status=upload.status,
        review_status=extraction.review_status,
        model=extraction.model,
        prompt_version=extraction.prompt_version,
        description=extraction.description,
        tags=extraction.tags,
        has_table=extraction.has_table,
        columns=columns,
        rows=rows,
        low_confidence_cells=[
            CellPosition.model_validate(c) for c in extraction.low_confidence_cells
        ],
        reviewed_by=extraction.reviewed_by,
        reviewed_at=extraction.reviewed_at,
    )


@router.get("/{upload_id}/extraction", response_model=ExtractionRead)
def get_extraction(upload_id: int, db: DbSession, user: CurrentUser) -> ExtractionRead:
    """Anyone who can see the upload can see what AI read from it."""
    upload = _get_upload(db, upload_id, user)
    return _read(upload, _get_extraction(db, upload))


@router.put("/{upload_id}/extraction", response_model=ExtractionRead)
def update_extraction(
    upload_id: int, body: ExtractionUpdate, db: DbSession, user: CurrentUser
) -> ExtractionRead:
    """Replace the table with the reviewer's corrected version."""
    upload = _get_upload(db, upload_id, user)
    extraction = _get_extraction(db, upload)
    _check_can_review(db, upload, user)
    _check_needs_review(upload)

    columns = [c.strip() for c in body.columns]
    if any(not c or len(c) > 200 for c in columns):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Column names must be 1-200 characters",
        )
    # DuckDB (like SQL) treats "Kits" and "kits" as the same column name
    if len({c.lower() for c in columns}) != len(columns):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Column names must be unique"
        )
    if any(len(r) != len(columns) for r in body.rows):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Every row needs one value per column",
        )

    assert upload.processed_key is not None  # NEEDS_REVIEW always has a table
    old_columns, old_rows = tables.read_table(upload.processed_key)

    # Rewrite first, then update metadata: if the write fails, nothing changed
    try:
        profile = tables.write_table(upload.processed_key, columns, body.rows)
    except duckdb.Error as err:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Couldn't save the table; try again",
        ) from err
    apply_profile(db, upload, upload.processed_key, profile)
    # A flag stays only while the cell is untouched; an edited cell was checked
    extraction.low_confidence_cells = [
        cell
        for cell in extraction.low_confidence_cells
        if _same_cell(cell, old_columns, old_rows, columns, body.rows)
    ]
    db.commit()
    return _read(upload, extraction)


def _same_cell(
    cell: dict[str, int],
    old_columns: list[str],
    old_rows: list[list[str]],
    new_columns: list[str],
    new_rows: list[list[str]],
) -> bool:
    r, c = cell["row"], cell["column"]
    if r >= len(new_rows) or c >= len(new_columns):
        return False
    if r >= len(old_rows) or c >= len(old_columns):  # pragma: no cover (stale flag)
        return False
    return old_columns[c] == new_columns[c] and old_rows[r][c] == new_rows[r][c]


@router.post("/{upload_id}/extraction/approve", response_model=ExtractionRead)
def approve_extraction(
    upload_id: int, db: DbSession, user: CurrentUser
) -> ExtractionRead:
    """A person checked the table: it becomes ordinary, usable data (READY)."""
    upload = _get_upload(db, upload_id, user)
    extraction = _get_extraction(db, upload)
    _check_can_review(db, upload, user)
    _check_needs_review(upload)

    upload.status = models.DataStatus.READY
    extraction.review_status = models.ReviewStatus.APPROVED
    extraction.reviewed_by = user.id
    extraction.reviewed_at = datetime.now(UTC)
    db.commit()
    return _read(upload, extraction)

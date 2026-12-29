# Core entities: this class defines what the API accepts and returns
# Simply - what objects or entities are persisted or exchanged within the system
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from durango.db.models import DataStatus, WorkspaceRole

# raw file bytes (what is actually uploaded), as the main function of the program is for users to upload their data or images
# file metadata
# user information

# total data stored / data profile
#   compilation of the above, but per user


class ORMModel(BaseModel):
    """Base for responses built from SQLAlchemy objects."""

    model_config = ConfigDict(from_attributes=True)
    # Pydantic reads attributes from a SQLAlchmey object


# expected when creating a user
class UserCreate(BaseModel):  # UserBase
    username: str = Field(min_length=3, max_length=50, pattern=r"^[a-zA-Z0-9_]+$")
    email: EmailStr = Field(max_length=60)


# properties returned to the client (Response - omits password)
class UserRead(ORMModel):  # UserBase
    # allows Pydantic to read data directly from ORM/database objects
    # model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: EmailStr
    created_at: datetime


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    owner_id: int


class WorkspaceRead(ORMModel):
    id: int
    name: str
    owner_id: int
    created_at: datetime


class WorkspaceMemberRead(ORMModel):
    user_id: int
    role: WorkspaceRole


class DatasetColumnRead(ORMModel):
    position: int
    name: str
    data_type: str
    null_count: int | None


class DataUploadRead(ORMModel):
    id: int
    user_id: int
    workspace_id: int | None
    title: str
    description: str | None
    original_filename: str
    size_bytes: int
    row_count: int | None
    status: DataStatus
    created_at: datetime


class DatasetDetail(DataUploadRead):
    columns: list[DatasetColumnRead]


class UploadInit(BaseModel):
    """First step: client describes the file about to be uploaded"""

    user_id: int
    filename: str = Field(min_length=1, max_length=200)
    size_bytes: int = Field(gt=0, le=250 * 1024 * 1024)
    title: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=200)
    workspace_id: int | None = None


class PresignedPost(BaseModel):
    url: str
    fields: dict[str, str]
    expires_in: int


class UploadInitResponse(BaseModel):
    upload: DataUploadRead
    presigned: PresignedPost


class DownloadUrl(BaseModel):
    url: str
    expires_in: int


class DatasetPreview(BaseModel):
    columns: list[str]
    rows: list[list[Any]]
    offset: int
    limit: int
    total_rows: int | None


# class UserUpdate
# class DatasetUpdate
# class ColumnProfile
# class QueryRequest # for a DuckDB filter, group, agg
# class QueryResult
# class WorkspaceMemberCreate
# class Page[T]

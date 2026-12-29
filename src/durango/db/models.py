# defines structure of my database tables
from __future__ import annotations

import enum
from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,  # special object that generates SQL function calls rather than executing Python code
)

# Mapped and mapped_column declare a column together with its Python type
from sqlalchemy.orm import Mapped, mapped_column, relationship

from durango.db.database import Base


# Mixin - small class we inherit from to add shared columns
class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),  # generates values in Python via the ORM
        server_default=func.now(),  # defines database-level DEFAULT constraint in SQL
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
        onupdate=func.now(),
    )


# setup proper relationships now, accounts/uploads associated with users
class User(TimestampMixin, Base):  # TimestampMixin
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # the identity provider's id for this person (the token's `sub` claim):
    # how we recognize them on every request; never changes
    auth_subject: Mapped[str] = mapped_column(String(255), unique=True)
    # profile fields below are copied from the token on sign-in
    username: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)

    subscription: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # if theres an image file uploaded, stores just the file name
    # included, bc want to make this a collaborative platform
    profile_picture: Mapped[str | None] = mapped_column(
        String(200), nullable=True, default=None
    )

    uploads: Mapped[list[FileMetadata]] = relationship(
        back_populates="user"
    )  # one row for each data upload, information stored as FileMetadata
    workspaces: Mapped[list[WorkspaceMember]] = relationship(back_populates="user")

    # for when theres images on file, we return
    @property
    def profile_pic_path(self) -> str:
        if self.profile_picture:
            return f"uploads/images/{self.profile_picture}"
        return "static/images/default.jpg"


class Workspace(TimestampMixin, Base):
    # each workspace will hold data visuals, associated tables, stories, AI chats, etc.
    __tablename__ = "workspaces"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(100))
    # content: Mapped[str] = mapped_column(Text)
    owner_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=False, index=True
    )

    # delete-orphan extends delete so that if a child is removed from the parent's collection, child is marked for deletion from the db
    members: Mapped[list[WorkspaceMember]] = relationship(
        back_populates="workspace", cascade="all, delete-orphan"
    )
    # cascade= here means the deletion is on the database side

    uploads: Mapped[list[FileMetadata]] = relationship(back_populates="workspace")

    # will need '@property' for each type of visual/table in the workspace


class WorkspaceRole(enum.StrEnum):
    OWNER = "owner"
    EDITOR = "editor"
    VIEWER = "viewer"


class WorkspaceMember(Base):
    """Which users belong to which workspaces and what is their role"""

    __tablename__ = "workspace_members"

    workspace_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    # ondelete="CASCADE" means that when the parent Foreign Key gets deleted, the child here gets deleted as well
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=False, primary_key=True, index=True
    )
    role: Mapped[WorkspaceRole] = mapped_column(
        Enum(WorkspaceRole, native_enum=False, length=20), default=WorkspaceRole.VIEWER
    )  # native_enum=False stores the enum as a plain VARCHAR

    workspace: Mapped[Workspace] = relationship(back_populates="members")
    user: Mapped[User] = relationship(
        back_populates="workspaces"
    )  # workspaces because each is a user's workspace


class DataStatus(enum.StrEnum):
    PENDING = "pending"
    UPLOADED = "uploaded"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


class FileMetadata(TimestampMixin, Base):  # metadata of the upload
    """Metadata for one uploaded file. The bytes live in storage at `storage_key`."""

    __tablename__ = "file_metadata"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=False, index=True
    )
    # id of the workspace the data is in, could be multiple workspaces, or could be in none
    workspace_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workspaces.id", ondelete="SET NULL"), index=True
    )
    # title will need a default given value if the user doesn't give it one
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(
        String(200), nullable=True, default=None
    )
    original_filename: Mapped[str] = mapped_column(String(200))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    row_count: Mapped[int | None] = mapped_column(BigInteger)
    error_message: Mapped[str | None] = mapped_column(Text)

    # return the link where the image of the data is stored in S3
    # data_image: Mapped[str | None] = mapped_column(
    #     String(200), nullable=True, default=None
    # )

    user: Mapped[User] = relationship(back_populates="uploads")
    workspace: Mapped[Workspace | None] = relationship(back_populates="uploads")
    columns: Mapped[list[DatasetColumn]] = relationship(
        back_populates="dataset",
        cascade="all, delete-orphan",
        order_by="DatasetColumn.position",
    )
    # link to the file/upload contents, which will be in S3, of where the raw bytes are stored
    storage_key: Mapped[str] = mapped_column(String(500), unique=True)
    processed_key: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[DataStatus] = mapped_column(
        Enum(DataStatus, native_enum=False, length=20), default=DataStatus.PENDING
    )

    # this will be a path to S3
    # @property
    # def image_path(self) -> str:
    #     if self.data_image:
    #         return f"uploads/images/{self.data_image}"
    #     return "static/images/default.jpg"


class DatasetColumn(Base):  # data extracted from the upload
    __tablename__ = "dataset_columns"
    __table_args__ = (UniqueConstraint("dataset_id", "position"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dataset_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("file_metadata.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int]  # position is the column's order in the fule
    name: Mapped[str] = mapped_column(String(200))
    data_type: Mapped[str] = mapped_column(String(200))
    null_count: Mapped[int | None] = mapped_column(BigInteger)

    dataset: Mapped[FileMetadata] = relationship(back_populates="columns")

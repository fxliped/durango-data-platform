# defines structure of my database tables
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from durango.db.database import Base


# setup proper relationships now, accounts/uploads associated with users
class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String, unique=True, nullable=False)

    subscription: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # if theres an image file uploaded, stores just the file name
    # included, bc want to make this a collaborative platform
    profile_picture: Mapped[str | None] = mapped_column(
        String(200), nullable=True, default=None
    )

    uploads: Mapped[list[FileMetadata]] = relationship(
        back_populates="user"
    )  # one row for each data upload, information stored as FileMetadata
    workspaces: Mapped[list[Workspace]] = relationship(back_populates="user")

    # for when theres images on file, we return
    @property
    def profile_pic_path(self) -> str:
        if self.profile_picture:
            return f"uploads/images/{self.profile_picture}"
        return "static/images/default.jpg"


class Workspace(Base):
    # each workspace will hold data visuals, associated tables, stories, AI chats, etc.
    __tablename__ = "workspaces"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=False, index=True
    )
    date_created: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )

    user: Mapped[User] = relationship(back_populates="workspaces")
    uploads: Mapped[list[FileMetadata]] = relationship(back_populates="workspaces")

    # will need '@property' for each type of visual/table in the workspace


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"

    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=False, index=True
    )
    username: Mapped[str] = mapped_column(
        String, ForeignKey("username.id"), nullable=False, index=True
    )


class FileMetadata(Base):  # metadata of the upload
    __tablename__ = "file_metadata"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # link to the file/upload contents, which will be in S3, of where the raw bytes are stored
    file_location: Mapped[str] = mapped_column(String, nullable=False)

    # an upload will have a title, but maybe no description
    # title will need a default given value if the user doesn't give it one
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(
        String(200), nullable=True, default=None
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=False, index=True
    )
    # id of the workspace the data is in, could be multiple workspaces, or could be in none
    workspace_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workspaces.id"), index=True
    )

    date_uploaded: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
    )
    last_updated: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
    )
    # return the link where the image of the data is stored in S3
    data_image: Mapped[str | None] = mapped_column(
        String(200), nullable=True, default=None
    )

    user: Mapped[User] = relationship(back_populates="uploads")

    # this will be a path to S3
    @property
    def image_path(self) -> str:
        if self.data_image:
            return f"uploads/images/{self.data_image}"
        return "static/images/default.jpg"


class ExtractedData(Base):  # data extracted from the upload
    __tablename__ = "extracted_data"

    data_columns: Mapped[str] = mapped_column(Text, nullable=False)

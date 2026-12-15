# defines structure of my database tables
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from durango.db.database import Base


# setup proper relationships now, accounts/postings associated with users
class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String, unique=True, nullable=False)

    subscription: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # if theres an image file uploaded, stores just the file name
    image_file: Mapped[str | None] = mapped_column(
        String(200), nullable=True, default=None
    )

    uploads: Mapped[list[Upload]] = relationship(back_populates="user")
    workspaces: Mapped[list[Workspace]] = relationship(back_populates="user")

    # for when theres images on file, we return
    @property
    def image_path(self) -> str:
        if self.image_file:
            return f"uploads/images/{self.image_file}"
        return "static/images/default.jpg"


class Upload(Base):
    __tablename__ = "uploads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # content holds the upload contents, could change later, can be csv/tsv etc., but just convert to .txt for now
    content: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    data_columns: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=False, index=True
    )
    date_uploaded: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
    )
    last_updated: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
    )

    user: Mapped[User] = relationship(back_populates="uploads")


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

    # will need '@property' for each type of visual/table in the workspace

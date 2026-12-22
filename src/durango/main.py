from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated  # type safe dependencies

from fastapi import Depends, FastAPI, HTTPException, status  # , Request

# from fastapi.staticfiles import StaticFiles
# from fastapi.exceptions import RequestValidationError
# from fastapi.responses import JSONResponse
# from fastapi.templating import Jinja2Templates
# from starlette.exceptions import HTTPException as StarletteHTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from durango.db import models
from durango.db.database import engine, get_db
from durango.db.schemas import (
    DataUploadRead,
    UserCreate,
    UserRead,
    WorkspaceCreate,
    WorkspaceRead,
)

# Base.metadata.create_all(bind=engine)  # idempotent


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    yield
    engine.dispose()


app = FastAPI(title="Durango API", lifespan=lifespan)

# tells, in a type hint, that the parameter is a SQLAlchemy `Session`, and FastAPI should get its value by calling get_db() for each request
DbSession = Annotated[
    Session, Depends(get_db)
]  # write the dependency once. 'Dependency injection'


# --- health ---
@app.get("/health")
def health(db: DbSession) -> dict[str, str]:
    db.execute(text("SELECT 1"))
    return {"status": "ok"}


# app.mount("/static", StaticFiles(directory="static"), name="static")
# app.mount(
#     "/uploads", StaticFiles(directory="uploads"), name="uploads"
# )  # create /uploads url prefix, and serves files from this uploads directory

# creating an engine instance that knows where HTML blueprints live
# bridges gap between Python backend data and frontend HTML
# templates = Jinja2Templates(directory="templates")


# For our "home"
# @app.get("/", include_in_schema=False, name="home")
# @app.get("/posts", include_in_schema=False, name="posts")
# def home(request: Request, db: Annotated[Session, Depends(get_db)]):
#     # querying the database for all uploads
#     result = db.execute(select(models.Upload))
#     uploads = result.scalars().all()
#     return templates.TemplateResponse(
#         request,
#         "home.html",
#         {"uploads": uploads, "title": "Home"},
#     )


# # HTML route for a single upload
# @app.get("/uploads/{upload_id}", include_in_schema=False)
# def upload_data(
#     request: Request, upload_id: int, db: Annotated[Session, Depends(get_db)]
# ):
#     # querying the database for the single upload we want
#     result = db.execute(select(models.Upload).where(models.Upload.id == upload_id))
#     upload = result.scalars().first()
#     if upload:
#         description = upload.description[:50]
#         return templates.TemplateResponse(
#             request,
#             "upload.html",
#             {"upload": upload, "title": description},
#         )
#     raise HTTPException(
#         status_code=status.HTTP_404_NOT_FOUND, detail="Upload not found"
#     )


# @app.get("/users/{user_id}/uploads", include_in_schema=False, name="user_uploads")
# def user_uploads_page(
#     request: Request, user_id: int, db: Annotated[Session, Depends(get_db)]
# ):
#     result = db.execute(select(models.User).where(models.User.id == user_id))
#     user = result.scalars().first()
#     if not user:
#         raise HTTPException(
#             status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
#         )
#     result = db.execute(select(models.Upload).where(models.Upload.user_id == user_id))
#     uploads = result.scalars().all()
#     return templates.TemplateResponse(
#         request,
#         "user_posts.html",
#         {"uploads": uploads, "user": user, "title": f"{user.username}'s Uploads"},
#     )


# ABOVE: our HTML routes
# BELOW: our API routes

# --- users ---


# Creating a user
@app.post(
    "/api/users",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
)
def create_user(user: UserCreate, db: DbSession) -> models.User:
    # dependency injection, tells the framework to auto run a separate helper function (a "dependency") b4 route handler executes
    # get_db gets the session, FastAPI cleans this up for us, each reqeust gets its own db connection

    # checking for existing username
    result = db.execute(
        select(models.User).where(models.User.username == user.username)
    )
    existing_user = result.scalars().first()
    if existing_user:
        # stop execution and return HTTP error response to the client
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,  # hardcoded constant
            detail="Username already exists",
        )

    # checking for existing email
    result = db.execute(select(models.User).where(models.User.email == user.email))
    existing_email = result.scalars().first()
    if existing_email:
        # stop execution and return HTTP error response to the client
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,  # hardcoded constant
            detail="Email already exists",
        )

    # if username and email are new/unique
    new_user = models.User(
        username=user.username,
        email=user.email,
    )
    db.add(new_user)  # adds new user to the passed in db
    db.commit()
    db.refresh(new_user)  # reloads the object from the database

    return new_user  # pydantic converts this to the UserResponse


# Getting a user
@app.get("/api/users/{user_id}", response_model=UserRead)
def get_user(user_id: int, db: DbSession) -> models.User:
    # execute db query to find the user with the user_id
    result = db.execute(select(models.User).where(models.User.id == user_id))
    # get first user object from our db
    user = result.scalars().first()

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )
    return user


# Getting a user's uploads
@app.get("/api/users/{user_id}/uploads", response_model=list[DataUploadRead])
def list_user_uploads(user_id: int, db: DbSession) -> list[models.FileMetadata]:
    result = db.execute(select(models.User).where(models.User.id == user_id))
    user = result.scalars().first()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )
    statement = (
        select(models.FileMetadata)
        .where(models.FileMetadata.user_id == user_id)
        .order_by(models.FileMetadata.created_at.desc())
    )
    uploads = list(db.scalars(statement))  # result.scalars().all()
    return uploads


# --- workspaces ---
# creating a workspace
@app.post(
    "/api/workspaces", response_model=WorkspaceRead, status_code=status.HTTP_201_CREATED
)
def create_workspace(workspace: WorkspaceCreate, db: DbSession) -> models.Workspace:
    if db.get(models.User, workspace.owner_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Owner not found"
        )
    new_workspace = models.Workspace(name=workspace.name, owner_id=workspace.owner_id)
    new_workspace.members.append(
        models.WorkspaceMember(
            user_id=workspace.owner_id, role=models.WorkspaceRole.OWNER
        )
    )
    db.add(new_workspace)  # adds new user to the passed in db
    db.commit()
    db.refresh(new_workspace)  # reloads the object from the database

    return new_workspace


@app.get("/api/workspace/{workspace_id}", response_model=WorkspaceRead)
def get_workspace(workspace_id: int, db: DbSession) -> models.Workspace:
    result = db.execute(
        select(models.Workspace).where(models.Workspace.id == workspace_id)
    )
    workspace = result.scalars().first()
    # ws = db.get(models.Workspace, workspace_id)

    if workspace is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found"
        )
    return workspace


# @app.get("api/uploads", response_model=list[DataUploadRead])
# def get_posts(db: Annotated[Session, Depends(get_db)]):
#     result = db.execute(select(models.FileMetadata))
#     uploads = result.scalars().all()
#     return uploads


# Creating an upload
# @app.post(
#     "/api/uploads",
#     response_model=DataUploadRead,
#     status_code=status.HTTP_201_CREATED,
# )
# def create_upload(upload: DataUploadRead, db: DbSession):
#     result = db.execute(select(models.User).where(models.User.id == upload.user_id))
#     user = result.scalars().first()

#     if not user:
#         # stop execution and return HTTP error response to the client
#         raise HTTPException(
#             status_code=status.HTTP_404_NOT_FOUND,  # hardcoded constant
#             detail="User not found",
#         )

#     new_upload = models.FileMetadata(
#         type=upload.type, content=upload.content, user_id=upload.user_id
#     )
#     db.add(new_upload)  # adds new user to the passed in db
#     db.commit()
#     db.refresh(new_upload)  # reloads the object from the database

#     return new_upload


# Getting an upload from the API
@app.get("/api/uploads/{upload_id}", response_model=DataUploadRead)
def get_upload(upload_id: int, db: DbSession) -> models.FileMetadata:
    result = db.execute(
        select(models.FileMetadata).where(models.FileMetadata.id == upload_id)
    )
    upload = result.scalars().first()

    if upload is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Upload not found"
        )
    return upload


# getting per-column stats: nulls, min/max, distinct counts, etc.
# @app.get("api/datasets/{id}/profile", response_model=UploadResponse)
# def get_column_stats()

# @app.exception_handler(StarletteHTTPException)
# def general_http

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated  # type safe dependencies

from fastapi import (  # , Request
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    UploadFile,
    status,
)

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
from durango.storage import FileTooLargeError, save_upload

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


@app.get("/api/workspaces/{workspace_id}", response_model=WorkspaceRead)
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

ALLOWED_EXTENSIONS = {".csv": "text/csv", ".tsv": "text/tab-seperated-values"}


# Creating an upload
# Form() is used because the uploads arrive as multipart from data
@app.post(
    "/api/uploads",
    response_model=DataUploadRead,
    status_code=status.HTTP_201_CREATED,
)
def create_upload(
    file: Annotated[UploadFile, File(description="A CSV or TSV file")],
    # upload: DataUploadRead,
    db: DbSession,
    user_id: Annotated[
        int, Form()
    ],  # TEMP, will come from the logged in user once auth exists
    title: Annotated[str | None, Form(max_length=200)] = None,
    description: Annotated[str | None, Form(max_length=200)] = None,
    workspace_id: Annotated[int | None, Form()] = None,
):
    if db.get(models.User, user_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )
    if workspace_id and db.get(models.Workspace, workspace_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found"
        )

    filename = file.filename or "upload"
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "Only .csv and .tsv files are supported",
        )

    try:
        storage_key, size = save_upload(file.file, user_id, suffix)
    except FileTooLargeError:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, "File is larger than 250 MB"
        ) from None

    upload = models.FileMetadata(
        user_id=user_id,
        workspace_id=workspace_id,
        title=title,
        description=description,
        original_filename=filename,
        content_type=ALLOWED_EXTENSIONS[suffix],
        size_bytes=size,
        storage_key=storage_key,
    )
    db.add(upload)  # adds new user to the passed in db
    db.commit()
    db.refresh(upload)  # reloads the object from the database

    return upload


# # Getting an upload from the API
# @app.get("/api/uploads/{upload_id}", response_model=DataUploadRead)
# def get_upload(upload_id: int, db: DbSession) -> models.FileMetadata:
#     result = db.execute(
#         select(models.FileMetadata).where(models.FileMetadata.id == upload_id)
#     )
#     upload = result.scalars().first()

#     if upload is None:
#         raise HTTPException(
#             status_code=status.HTTP_404_NOT_FOUND, detail="Upload not found"
#         )
#     return upload


# getting per-column stats: nulls, min/max, distinct counts, etc.
# @app.get("api/datasets/{id}/profile", response_model=UploadResponse)
# def get_column_stats()

# @app.exception_handler(StarletteHTTPException)
# def general_http

from typing import Annotated  # type safe dependencies

from fastapi import Depends, FastAPI, HTTPException, status  # , Request
from fastapi.staticfiles import StaticFiles

# from fastapi.exceptions import RequestValidationError
# from fastapi.responses import JSONResponse
# from fastapi.templating import Jinja2Templates
# from starlette.exceptions import HTTPException as StarletteHTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from durango.db import models
from durango.db.database import Base, engine, get_db
from durango.db.schemas import (
    UserCreate,
    UserResponse,
)  # , UploadCreate, UploadResponse

Base.metadata.create_all(bind=engine)  # idempotent

app = FastAPI()

app.mount("/static", StaticFiles(directory="static"), name="static")
app.mount(
    "/uploads", StaticFiles(directory="uploads"), name="uploads"
)  # create /uploads url prefix, and serves files from this uploads directory


def main():
    print("Hello from durango-data-platform!")


# creating a user
@app.post(
    "/api/users",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_user(user: UserCreate, db: Annotated[Session, Depends(get_db)]):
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


@app.get("/api/users/{user_id}", response_model=UserResponse)
def get_user(user_id: int, db: Annotated[Session, Depends(get_db)]):
    # execute db query to find the user with the user_id
    result = db.execute(select(models.User).where(models.User.id == user_id))
    # get first user object from our db
    user = result.scalars().first()

    if user:
        return user

    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")


# @app.get("/api/uploads", response_model=list[UploadResponse])
# def get_uploads():
#     return uploads

# # creating an upload
# @app.post(
#     "/api/uploads",
#     response_model=UploadResponse,
#     status_code=status.HTTP_201_CREATED,
# )
# def create_upload(upload: UploadCreate):
#     new_id = max(p["id"] for p in uploads) + 1 if uploads else 1
#     new_upload = {

#     }


if __name__ == "__main__":
    main()

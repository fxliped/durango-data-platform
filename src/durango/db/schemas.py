# Core entities: this class defines what we return and accept from the API
# Simply - what objects or entities are persisted or exchanged within the system
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field

# raw file bytes (what is actually uploaded), as the main function of the program is for users to upload their data or images
# class DataUploads(BaseModel):
#     filetype

# file metadata

# total data stored / data profile
#   compilation of the above, but per user

# user information


# UserBase is what is shared across UserCreate and UserResponse
class UserBase(BaseModel):
    username: str = Field(min_length=3, max_length=20)
    email: EmailStr = Field(max_length=60)
    id: int
    profile_link: str
    is_active: bool


# expected when creating a user
class UserCreate(UserBase):
    password: str = Field(min_length=8)


# properties returned to the client (Response - omits password)
class UserResponse(UserBase):
    # allows Pydantic to read data directly from ORM/database objects
    model_config = ConfigDict(from_attributes=True)

    id: int
    upload_path: str
    upload_file: str | None


class UploadBase(BaseModel):
    type: str = Field(min_length=1)
    content: str = Field(min_length=1)


class UploadCreate(UploadBase):
    user_id: int  # TEMP, when we setup authentication we'll get current user from the session


class UploadResponse(UploadBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    date_uploaded: datetime
    user: UserResponse  # when loading a response, can also load the user. get full user data in the JSON

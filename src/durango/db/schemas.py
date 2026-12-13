# Core entities: this class defines what we return and accept from the API
# Simply - what objects or entities are persisted or exchanged within the system
from pydantic import BaseModel, ConfigDict, EmailStr, Field

# raw file bytes (what is actually uploaded), as the main function of the program is for users to upload their data or images
# class DataUploads(BaseModel):
#     filetype

# file metadata

# total data stored / data profile
#   compilation of the above, but per user

# user information


class UserBase(BaseModel):
    email: EmailStr
    username: str = Field(min_length=3, max_length=20)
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

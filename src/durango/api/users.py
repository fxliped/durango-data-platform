from fastapi import APIRouter

from durango.api.auth import CurrentUser
from durango.db import models
from durango.db.schemas import UserRead

router = APIRouter(prefix="/api", tags=["users"])


@router.get("/me", response_model=UserRead)
def read_me(user: CurrentUser) -> models.User:
    """The signed-in user (created on their first request)."""
    return user

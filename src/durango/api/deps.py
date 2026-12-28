from typing import Annotated  # type safe dependencies

from fastapi import Depends
from sqlalchemy.orm import Session

from durango.db.database import get_db

# tells, in a type hint, that the parameter is a SQLAlchemy `Session`, and FastAPI should get its value by calling get_db() for each request
DbSession = Annotated[
    Session, Depends(get_db)
]  # write the dependency once. 'Dependency injection'

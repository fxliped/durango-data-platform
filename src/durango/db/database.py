# holds main database code, and will be imported by our main.py and models.py files

from sqlalchemy import MetaData, create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from durango.config import settings

SQLALCHEMY_DATABASE_URL = settings.database_url

# what could this possibly mean?
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


# one engine for when the app starts, and keeps a connection pool
# engine is the starting point for any SQLAlchemy application
engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    pool_pre_ping=True,  # checks a connection is alive before using it
)

# this creates database sessions
# each session is a transaction with the database
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


# Dependency to yield a DB session per request
# a FastAPI dependency, for each request, it opens a session, give it the route, and closes it after
def get_db():
    # acts as a context manager, and dependency manager
    with SessionLocal() as db:
        yield db

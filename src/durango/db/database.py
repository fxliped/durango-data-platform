# holds main database code, and will be imported by our main.py and models.py files

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from durango.config import settings

SQLALCHEMY_DATABASE_URL = settings.database_url

# one engine for when the app starts, and keeps a connection pool
# engine is the starting point for any SQLAlchemy application
engine = create_engine(
    SQLALCHEMY_DATABASE_URL  # ,
    # pool_size=5, # connections kept open
    # max_overflow=10, #extra sessions allowed under load
    # pool_pre_ping=True, # checks a connection is alive before using it
    # , connect_args={"check_same_thread": False}
)

# this creates database sessions
# each session is a transaction with the database
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


# Dependency to yield a DB session per request
def get_db():
    # acts as a context manager, and dependency manager
    with SessionLocal() as db:
        yield db

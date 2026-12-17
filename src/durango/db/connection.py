import psycopg
from sqlalchemy import text

from durango.config import settings
from durango.db.database import engine

# is this in the right file?
# @lru_cache
# def get_settings():
#     return durango.config.Settings()


# AI said the class is not doing anything yet, so remove it
# so, this is really just a one-off script now
# class PostgresConnector:


def test_connection() -> None:
    """Check that we can reach Postgres"""
    # fail fast if the server is unreachable
    try:
        with (
            psycopg.connect(
                host=settings.host,
                port=settings.port,
                dbname=settings.db,
                user=settings.user,
                password=settings.password.get_secret_value(),
                connect_timeout=5,
            ) as conn,
            conn.cursor() as cur,
        ):
            cur.execute("SELECT version();")
            db_version = cur.fetchone()  # [0]
            print("Success. Connected to:", db_version)
    # except Exception as e:
    except psycopg.OperationalError as e:
        print("Connection failed:", e)


if __name__ == "__main__":
    # connection = PostgresConnector()
    # connection.test_connection()
    test_connection()

    # using engine to connect, and show the database exists and we can reach it
    with engine.connect() as conn:
        print(conn.execute(text("SELECT current_database()")).scalar())

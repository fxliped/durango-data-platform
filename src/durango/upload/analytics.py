"""Read-only analytics over processed Parquet files, straight from S3 with DuckDB."""

from typing import Any

from durango.upload.formats import sql_str
from durango.upload.processing import connect_duckdb
from durango.upload.storage import s3_uri

MAX_PREVIEW_ROWS = 500


# Why do we need this function/file. Why is a preview important?
# Why the question marks in the query, and the list comprehension for the columns and rows?
def preview(
    parquet_key: str, limit: int, offset: int = 0
) -> tuple[list[str], list[list[Any]]]:
    """First `limit` rows after `offset`. DuckDB only fetches the row groups it needs."""
    with connect_duckdb() as con:
        rel = con.execute(
            f"SELECT * FROM read_parquet({sql_str(s3_uri(parquet_key))}) LIMIT ? OFFSET ?",
            [limit, offset],
        )
        columns = [d[0] for d in rel.description]
        rows = [list(r) for r in rel.fetchall()]
    return columns, rows

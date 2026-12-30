"""Turn a raw upload into an analytics-ready Parquet file, and record its schema"""

from urllib.parse import urlparse

import duckdb

from durango.config import get_s3_settings
from durango.db import models
from durango.db.database import SessionLocal
from durango.upload.storage import processed_key, s3_uri
from durango.worker.retry import is_transient

TABULAR_TYPES = {"text/csv", "text/tab-separated-values"}


def _sql_str(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _sql_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def connect_duckdb() -> duckdb.DuckDBPyConnection:

    s = get_s3_settings()
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs;")
    options = [
        "TYPE s3",
        # how does this "f"" syntax work for this?
        f"KEY_ID {_sql_str(s.access_key_id.get_secret_value())}",
        f"SECRET {_sql_str(s.secret_access_key.get_secret_value())}",
        f"REGION {_sql_str(s.region)}",
    ]
    if s.endpoint_url:
        url = urlparse(s.endpoint_url)
        options += [
            f"ENDPOINT {_sql_str(url.netloc)}",
            "URL_STYLE 'path'",
            f"USE_SSL {'true' if url.scheme == 'https' else 'false'}",
        ]
    con.execute(f"CREATE SECRET durango_s3 ({', '.join(options)})")
    return con


def process_upload(upload_id: int) -> None:
    """Background job opening its own DB session"""
    with SessionLocal() as db:
        upload = db.get(models.FileMetadata, upload_id)
        # below allows for idempotency
        if upload is None or upload.status != models.DataStatus.PROCESSING:
            return
        if upload.content_type not in TABULAR_TYPES:
            # what does this do, and why is this the case
            upload.status = models.DataStatus.READY
            db.commit()
            return

        out_key = processed_key(upload.user_id, upload.id)
        try:
            with connect_duckdb() as con:
                # Turning raw CSV/TSV into Parquet in one streaming pass inside DuckDB
                # What does the "FORMAT and COMPRESSION" part do?
                con.execute(
                    f"COPY (SELECT * FROM read_csv({_sql_str(s3_uri(upload.storage_key))})) "
                    f"TO {_sql_str(s3_uri(out_key))} (FORMAT parquet, COMPRESSION zstd)"
                )
                parquet = f"read_parquet({_sql_str(s3_uri(out_key))})"

                # Schema + profile, read from the Parquet (columnar -> fast)
                schema = con.execute(f"DESCRIBE SELECT * FROM {parquet}").fetchall()
                # how does the '.join' work?. Also, count(col) skips nulls so we can calculate nulls by doing the below
                null_counts = ", ".join(
                    f"count(*) - count({_sql_ident(col[0])})" for col in schema
                )
                row = con.execute(
                    f"SELECT count(*), {null_counts} FROM {parquet}"
                ).fetchone()
        except duckdb.Error as err:
            if is_transient(err):
                raise  # S3 unreachable/overloaded, not bad data: the worker retries
            upload.status = models.DataStatus.FAILED
            upload.error_message = str(err)[:1000]
            db.commit()
            return

        assert row is not None
        upload.row_count = row[0]
        upload.processed_key = out_key
        upload.columns = [
            models.DatasetColumn(
                position=i, name=col[0], data_type=col[1], null_count=row[i + 1]
            )
            for i, col in enumerate(schema)
        ]
        upload.status = models.DataStatus.READY
        db.commit()

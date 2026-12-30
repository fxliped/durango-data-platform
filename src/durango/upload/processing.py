"""Turn a raw upload into an analytics-ready Parquet file, and record its schema"""

from urllib.parse import urlparse

import duckdb

from durango.config import get_s3_settings
from durango.db import models
from durango.db.database import SessionLocal
from durango.upload import formats
from durango.upload.formats import sql_str
from durango.upload.storage import processed_key, s3_uri
from durango.worker.retry import is_transient


def _sql_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def install_duckdb_extensions() -> None:
    """Download the DuckDB extensions processing needs, once per worker start.

    INSTALL fetches from extensions.duckdb.org; it's a no-op when the extension is
    already on disk (~/.duckdb/extensions). Doing it here, not mid-job, means a job
    never needs internet access. Production images should run this at build time,
    so workers start offline too. https://duckdb.org/docs/stable/extensions/overview
    """
    with duckdb.connect() as con:
        for ext in formats.DUCKDB_EXTENSIONS:
            con.install_extension(ext)


def connect_duckdb() -> duckdb.DuckDBPyConnection:
    """A connection with S3 access. Only LOADs extensions (from disk); never downloads."""
    s = get_s3_settings()
    # No silent downloads: a missing extension is an error, not a network call
    con = duckdb.connect(config={"autoinstall_known_extensions": False})
    con.load_extension("httpfs")
    options = [
        "TYPE s3",
        # how does this "f"" syntax work for this?
        f"KEY_ID {sql_str(s.access_key_id.get_secret_value())}",
        f"SECRET {sql_str(s.secret_access_key.get_secret_value())}",
        f"REGION {sql_str(s.region)}",
    ]
    if s.endpoint_url:
        url = urlparse(s.endpoint_url)
        options += [
            f"ENDPOINT {sql_str(url.netloc)}",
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
        # The raw key keeps the suffix we validated at init, so it names the format
        fmt = formats.for_filename(upload.storage_key)
        if fmt is None:
            _fail(upload, "Unsupported file type")
        elif fmt.kind is formats.Kind.TABLE:
            _process_table(upload, fmt)
        else:
            _process_image(upload)
        db.commit()


def _fail(upload: models.FileMetadata, message: str) -> None:
    upload.status = models.DataStatus.FAILED
    upload.error_message = message[:1000]


def _process_image(upload: models.FileMetadata) -> None:
    """Seam for image extraction (vision -> a table, then profiled like any table).

    Until then an image is stored as-is: READY to download, with no rows or columns.

    The image branch replaces this body: leave the upload PROCESSING and queue the
    `durango.uploads.extract_image` task (pattern in durango.worker.tasks) through an
    `enqueue_image_extraction(upload_id)` in tasks.py, imported here inside the
    function (tasks imports this module). That task writes the extracted rows to
    `processed_key(...)` as Parquet, records columns/row_count, and sets READY;
    its UploadTask base marks the upload FAILED if it gives up.
    """
    upload.status = models.DataStatus.READY


def _process_table(upload: models.FileMetadata, fmt: formats.FileFormat) -> None:
    """Any tabular format -> one Parquet file + row count + column profile."""
    assert fmt.reader is not None
    out_key = processed_key(upload.user_id, upload.id)
    try:
        with connect_duckdb() as con:
            for ext in fmt.extensions:  # installed at worker start, loaded per job
                con.load_extension(ext)
            # Raw file -> Parquet in one streaming pass inside DuckDB; the format
            # only changes the reader. FORMAT/COMPRESSION choose the output file type
            # and its codec (zstd: small files that are still fast to read).
            con.execute(
                f"COPY (SELECT * FROM {fmt.reader(s3_uri(upload.storage_key))}) "
                f"TO {sql_str(s3_uri(out_key))} (FORMAT parquet, COMPRESSION zstd)"
            )
            parquet = f"read_parquet({sql_str(s3_uri(out_key))})"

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
        _fail(upload, str(err))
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

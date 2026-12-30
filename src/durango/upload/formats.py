"""Every file type Durango accepts, and how to read it. Adding a format = one entry."""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum


class Kind(StrEnum):
    TABLE = "table"  # rows and columns: converted to Parquet and profiled
    IMAGE = "image"  # stored as-is for now; image processing plugs in later


def sql_str(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


@dataclass(frozen=True)
class FileFormat:
    label: str
    suffixes: tuple[str, ...]
    content_type: str
    kind: Kind
    # Builds the DuckDB table function that reads the raw file, given its s3:// URI
    reader: Callable[[str], str] | None = None
    # DuckDB extensions the reader needs (httpfs is always loaded)
    extensions: tuple[str, ...] = ()


FORMATS: tuple[FileFormat, ...] = (
    FileFormat(
        "CSV",
        (".csv",),
        "text/csv",
        Kind.TABLE,
        reader=lambda uri: f"read_csv({sql_str(uri)})",
    ),
    FileFormat(
        "TSV",
        (".tsv",),
        "text/tab-separated-values",
        Kind.TABLE,
        reader=lambda uri: f"read_csv({sql_str(uri)})",
    ),
    FileFormat(
        "CSV (gzip)",
        (".csv.gz",),
        "application/gzip",
        Kind.TABLE,
        reader=lambda uri: f"read_csv({sql_str(uri)}, compression = 'gzip')",
    ),
    FileFormat(
        "TSV (gzip)",
        (".tsv.gz",),
        "application/gzip",
        Kind.TABLE,
        reader=lambda uri: f"read_csv({sql_str(uri)}, compression = 'gzip')",
    ),
    FileFormat(
        "Excel",
        (".xlsx",),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        Kind.TABLE,
        # First sheet, first row as the header. Excel stores every number as a
        # double, so numeric columns come out as DOUBLE, not BIGINT.
        # read_xlsx streams straight from S3 through httpfs like the other
        # readers (checked against RustFS), so no temp-file download is needed.
        reader=lambda uri: f"read_xlsx({sql_str(uri)}, header = true)",
        extensions=("excel",),
    ),
    FileFormat(
        "JSON",
        (".json",),
        "application/json",
        Kind.TABLE,
        # An array of objects; auto-detection also accepts newline-delimited JSON
        reader=lambda uri: f"read_json_auto({sql_str(uri)})",
    ),
    FileFormat(
        "NDJSON",
        (".ndjson", ".jsonl"),
        "application/x-ndjson",
        Kind.TABLE,
        reader=lambda uri: f"read_json({sql_str(uri)}, format = 'newline_delimited')",
    ),
    FileFormat(
        "Parquet",
        (".parquet",),
        "application/vnd.apache.parquet",
        Kind.TABLE,
        reader=lambda uri: f"read_parquet({sql_str(uri)})",
    ),
    FileFormat("PNG", (".png",), "image/png", Kind.IMAGE),
    FileFormat("JPEG", (".jpg", ".jpeg"), "image/jpeg", Kind.IMAGE),
    FileFormat("WEBP", (".webp",), "image/webp", Kind.IMAGE),
)

BY_SUFFIX = {suffix: fmt for fmt in FORMATS for suffix in fmt.suffixes}
# Longest first, so "x.csv.gz" matches ".csv.gz" before a shorter suffix could
_SUFFIXES_LONGEST_FIRST = sorted(BY_SUFFIX, key=len, reverse=True)


def match_suffix(filename: str) -> str | None:
    """The registered suffix `filename` ends with (case-insensitive), e.g. ".csv.gz".

    `Path.suffix` only sees the last one (".gz"), which can't tell CSV from TSV.
    """
    name = filename.lower()
    return next((s for s in _SUFFIXES_LONGEST_FIRST if name.endswith(s)), None)


def for_filename(filename: str) -> FileFormat | None:
    suffix = match_suffix(filename)
    return BY_SUFFIX[suffix] if suffix else None

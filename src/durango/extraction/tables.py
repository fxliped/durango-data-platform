"""Store an extracted table as Parquet in S3, and read it back for review.

Rows from an image end up exactly like a CSV upload: one Parquet file at the
upload's `processed_key`, profiled into `dataset_columns`. That way everything
downstream (preview, queries, insights) doesn't care where the data came from.
"""

import csv
import tempfile
from dataclasses import dataclass
from pathlib import Path

from durango.upload.formats import sql_str
from durango.upload.processing import _sql_ident, connect_duckdb
from durango.upload.storage import s3_uri


@dataclass(frozen=True)
class ColumnProfile:
    name: str
    data_type: str
    null_count: int


@dataclass(frozen=True)
class TableProfile:
    row_count: int
    columns: list[ColumnProfile]


def normalize(
    columns: list[str], rows: list[list[str]]
) -> tuple[list[str], list[list[str]]]:
    """Make the table rectangular with unique, non-empty headers.

    The model is asked to keep rows the same length as the header, but we never
    trust that: pad short rows (never drop data), and add columns for long ones.
    """
    width = max([len(columns), *(len(r) for r in rows)])
    names = [c.strip() for c in columns] + [""] * (width - len(columns))
    unique: list[str] = []
    seen: set[str] = set()  # lowercased: SQL names are case-insensitive
    for i, name in enumerate(names):
        name = (name or f"column_{i + 1}")[:200]  # dataset_columns.name limit
        candidate, n = name, 2
        while candidate.lower() in seen:  # "count", "Count" -> "count", "Count_2"
            candidate, n = f"{name}_{n}", n + 1
        unique.append(candidate)
        seen.add(candidate.lower())
    return unique, [r + [""] * (width - len(r)) for r in rows]


def write_table(key: str, columns: list[str], rows: list[list[str]]) -> TableProfile:
    """Write rows to Parquet at `key` and profile it.

    Goes through a CSV so DuckDB's type detection treats AI-read tables exactly
    like uploaded CSVs ("12" becomes a number, "007" stays text). Blank cells
    become NULL, which is what null counts and later queries expect.
    """
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "table.csv"
        with path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(columns)
            writer.writerows(rows)

        with connect_duckdb() as con:
            source = (
                f"read_csv({sql_str(str(path))}, header=true, delim=',', "
                "quote='\"', escape='\"')"
            )
            con.execute(
                f"COPY (SELECT * FROM {source}) "
                f"TO {sql_str(s3_uri(key))} (FORMAT parquet, COMPRESSION zstd)"
            )
            parquet = f"read_parquet({sql_str(s3_uri(key))})"
            schema = con.execute(f"DESCRIBE SELECT * FROM {parquet}").fetchall()
            # count(col) skips NULLs, so count(*) - count(col) = missing values
            null_counts = ", ".join(
                f"count(*) - count({_sql_ident(col[0])})" for col in schema
            )
            row = con.execute(
                f"SELECT count(*), {null_counts} FROM {parquet}"
            ).fetchone()

    assert row is not None  # an aggregate always returns one row
    return TableProfile(
        row_count=row[0],
        columns=[
            ColumnProfile(name=col[0], data_type=col[1], null_count=row[i + 1])
            for i, col in enumerate(schema)
        ],
    )


def read_table(key: str) -> tuple[list[str], list[list[str]]]:
    """Every row, as strings ("" for NULL), for the review table in the UI.

    Fine to read whole: a table read from one photo is small (hundreds of rows).
    """
    with connect_duckdb() as con:
        rel = con.execute(f"SELECT * FROM read_parquet({sql_str(s3_uri(key))})")
        columns = [d[0] for d in rel.description]
        rows = [["" if v is None else str(v) for v in r] for r in rel.fetchall()]
    return columns, rows

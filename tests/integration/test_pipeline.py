"""End-to-end: real S3 (RustFS locally / in CI) + DuckDB processing + preview.

Needs the S3 server from compose.yaml. Skipped locally if it isn't running;
in CI (where CI=true) a missing S3 is a failure, not a skip.
"""

import gzip
import io
import os
import uuid
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import duckdb
import httpx
import openpyxl
import pytest
from fastapi.testclient import TestClient

from durango.api import uploads
from durango.config import get_s3_settings
from durango.extraction import pipeline
from durango.upload import processing, storage
from durango.worker import tasks

pytestmark = pytest.mark.integration

BROKEN_CSV = b"name,count\n\xff\xfe\xfd,1\n"  # invalid UTF-8: DuckDB can't parse it


@pytest.fixture(scope="module", autouse=True)
def duckdb_extensions() -> None:
    """What the worker does at start. Downloads only if not on disk yet (fresh CI)."""
    processing.install_duckdb_extensions()


@pytest.fixture(autouse=True)
def real_s3(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A fresh bucket on the real S3 server for each test."""
    # Don't queue the job (no Redis needed): each test runs it explicitly, like the
    # worker would. In tests all sessions share one rolled-back connection.
    monkeypatch.setattr(uploads, "enqueue_processing", lambda upload_id: None)
    monkeypatch.setattr(tasks, "enqueue_image_extraction", lambda upload_id: None)
    get_s3_settings.cache_clear()
    storage.get_s3_client.cache_clear()
    endpoint = get_s3_settings().endpoint_url
    try:
        httpx.get(f"{endpoint}/health", timeout=2)
    except httpx.HTTPError, TypeError:
        if os.environ.get("CI"):
            raise
        pytest.skip("S3 server not running (docker compose up -d)")

    bucket = f"test-{uuid.uuid4().hex[:12]}"
    monkeypatch.setenv("S3_BUCKET", bucket)
    get_s3_settings.cache_clear()
    storage.get_s3_client.cache_clear()
    s3 = storage.get_s3_client()
    s3.create_bucket(Bucket=bucket)
    yield
    for obj in s3.list_objects_v2(Bucket=bucket).get("Contents", []):
        s3.delete_object(Bucket=bucket, Key=obj["Key"])
    s3.delete_bucket(Bucket=bucket)
    get_s3_settings.cache_clear()
    storage.get_s3_client.cache_clear()


def upload(
    client: TestClient, user_id: int, filename: str, body: bytes, ctype: str
) -> Any:
    """The full flow: init -> browser POSTs to S3 -> complete -> processing job."""
    init = client.post(
        "/api/uploads",
        json={"filename": filename, "size_bytes": len(body)},
    ).json()
    presigned = init["presigned"]
    s3 = httpx.post(
        presigned["url"],
        data=presigned["fields"],
        files={"file": (filename, body, ctype)},
    )
    assert s3.status_code == 204, s3.text
    upload_id = init["upload"]["id"]
    assert client.post(f"/api/uploads/{upload_id}/complete").status_code == 200
    processing.process_upload(upload_id)
    return client.get(f"/api/uploads/{upload_id}").json()


def test_csv_is_profiled_and_previewable(client: TestClient, user_id: int) -> None:
    csv = (
        b"city,population,founded\n"
        b"Durango,616000,1563-07-08\nTorreon,720000,1907-09-15\nOaxaca,,1532-04-25\n"
    )
    detail = upload(client, user_id, "cities.csv", csv, "text/csv")

    assert detail["status"] == "ready"
    assert detail["row_count"] == 3
    assert [
        (c["name"], c["data_type"], c["null_count"]) for c in detail["columns"]
    ] == [
        ("city", "VARCHAR", 0),
        ("population", "BIGINT", 1),
        ("founded", "DATE", 0),
    ]

    page = client.get(f"/api/uploads/{detail['id']}/preview?limit=2").json()
    assert page["columns"] == ["city", "population", "founded"]
    assert page["rows"] == [
        ["Durango", 616000, "1563-07-08"],
        ["Torreon", 720000, "1907-09-15"],
    ]
    assert page["total_rows"] == 3

    next_page = client.get(
        f"/api/uploads/{detail['id']}/preview?limit=2&offset=2"
    ).json()
    assert next_page["rows"] == [["Oaxaca", None, "1532-04-25"]]


def test_tsv_is_detected(client: TestClient, user_id: int) -> None:
    body = b"camp\tfamilies\nNorth\t120\n"
    detail = upload(client, user_id, "camps.tsv", body, "text/tab-separated-values")
    assert detail["status"] == "ready"
    assert [c["name"] for c in detail["columns"]] == ["camp", "families"]


def test_image_goes_through_the_image_job(client: TestClient, user_id: int) -> None:
    """AI extraction off (the default): the image job just marks it READY."""
    detail = upload(client, user_id, "map.png", b"\x89PNG\r\n\x1a\nfake", "image/png")
    assert detail["status"] == "processing"  # handed to the image job
    pipeline.extract_image(detail["id"])  # what the images-queue worker runs
    detail = client.get(f"/api/uploads/{detail['id']}").json()
    assert detail["status"] == "ready"
    assert detail["columns"] == []


def test_s3_enforces_the_size_policy(
    client: TestClient, user_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        storage, "MAX_UPLOAD_BYTES", 10
    )  # sign a policy allowing <= 10 bytes
    init = client.post(
        "/api/uploads", json={"filename": "a.csv", "size_bytes": 5}
    ).json()
    p = init["presigned"]
    resp = httpx.post(
        p["url"], data=p["fields"], files={"file": ("a.csv", b"x" * 50, "text/csv")}
    )
    assert resp.status_code == 400  # S3 itself refused the oversized file


def test_download_link_returns_original_bytes(client: TestClient, user_id: int) -> None:
    body = b"a,b\n1,2\n"
    detail = upload(client, user_id, "tiny.csv", body, "text/csv")
    url = client.get(f"/api/uploads/{detail['id']}/download").json()["url"]
    assert httpx.get(url).content == body


def test_unparseable_file_is_marked_failed(client: TestClient, user_id: int) -> None:
    detail = upload(client, user_id, "broken.csv", BROKEN_CSV, "text/csv")
    assert detail["status"] == "failed"
    assert detail["row_count"] is None
    assert detail["error_message"]  # the user is told why


def test_preview_is_409_when_failed(client: TestClient, user_id: int) -> None:
    detail = upload(client, user_id, "broken.csv", BROKEN_CSV, "text/csv")
    assert client.get(f"/api/uploads/{detail['id']}/preview").status_code == 409


# ---- other tabular formats: same outputs as CSV (Parquet, row_count, columns) ----
CITIES = (
    "SELECT * FROM (VALUES ('Durango', 616000), ('Torreon', 720000), ('Oaxaca', NULL))"
    " AS t(city, population)"
)


def columns(detail: Any) -> list[tuple[str, str, int]]:
    return [(c["name"], c["data_type"], c["null_count"]) for c in detail["columns"]]


def duckdb_file(tmp_path: Path, name: str, options: str) -> bytes:
    """Write the CITIES table with DuckDB's COPY ... TO, and return the file's bytes."""
    path = tmp_path / name
    duckdb.execute(f"COPY ({CITIES}) TO '{path}' ({options})")
    return path.read_bytes()


def test_xlsx_is_profiled(client: TestClient, user_id: int) -> None:
    # openpyxl writes files the way Excel does (shared strings, styles, zip)
    book = openpyxl.Workbook()
    sheet = book.active
    assert sheet is not None
    for row in [("city", "population"), ("Durango", 616000), ("Oaxaca", None)]:
        sheet.append(row)
    book.create_sheet("Notes").append(("ignored", "only the first sheet is read"))
    buffer = io.BytesIO()
    book.save(buffer)

    detail = upload(
        client,
        user_id,
        "cities.xlsx",
        buffer.getvalue(),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    assert detail["status"] == "ready", detail["error_message"]
    assert detail["row_count"] == 2
    # Excel keeps every number as a double
    assert columns(detail) == [("city", "VARCHAR", 0), ("population", "DOUBLE", 1)]

    page = client.get(f"/api/uploads/{detail['id']}/preview").json()
    assert page["rows"] == [["Durango", 616000.0], ["Oaxaca", None]]


def test_json_array_is_profiled(client: TestClient, user_id: int) -> None:
    body = (
        b'[{"city": "Durango", "population": 616000},'
        b' {"city": "Oaxaca", "population": null}]'
    )
    detail = upload(client, user_id, "cities.json", body, "application/json")
    assert detail["status"] == "ready", detail["error_message"]
    assert detail["row_count"] == 2
    assert columns(detail) == [("city", "VARCHAR", 0), ("population", "BIGINT", 1)]


@pytest.mark.parametrize("filename", ["cities.ndjson", "cities.jsonl"])
def test_ndjson_is_profiled(client: TestClient, user_id: int, filename: str) -> None:
    body = (
        b'{"city": "Durango", "population": 616000}\n'
        b'{"city": "Torreon", "population": 720000}\n'
        b'{"city": "Oaxaca"}\n'  # a missing key becomes NULL
    )
    detail = upload(client, user_id, filename, body, "application/x-ndjson")
    assert detail["status"] == "ready", detail["error_message"]
    assert detail["row_count"] == 3
    assert columns(detail) == [("city", "VARCHAR", 0), ("population", "BIGINT", 1)]


def test_parquet_is_profiled(client: TestClient, user_id: int, tmp_path: Path) -> None:
    body = duckdb_file(tmp_path, "cities.parquet", "FORMAT parquet")
    detail = upload(
        client, user_id, "cities.parquet", body, "application/vnd.apache.parquet"
    )
    assert detail["status"] == "ready", detail["error_message"]
    assert detail["row_count"] == 3
    assert columns(detail) == [("city", "VARCHAR", 0), ("population", "INTEGER", 1)]


def test_csv_gz_is_profiled(client: TestClient, user_id: int, tmp_path: Path) -> None:
    body = duckdb_file(tmp_path, "cities.csv.gz", "FORMAT csv, COMPRESSION gzip")
    detail = upload(client, user_id, "cities.csv.gz", body, "application/gzip")
    assert detail["status"] == "ready", detail["error_message"]
    assert detail["row_count"] == 3
    assert columns(detail) == [("city", "VARCHAR", 0), ("population", "BIGINT", 1)]


def test_tsv_gz_is_profiled(client: TestClient, user_id: int) -> None:
    body = gzip.compress(b"camp\tfamilies\nNorth\t120\nSouth\t80\n")
    detail = upload(client, user_id, "camps.tsv.gz", body, "application/gzip")
    assert detail["status"] == "ready", detail["error_message"]
    assert detail["row_count"] == 2
    assert [c["name"] for c in detail["columns"]] == ["camp", "families"]


def test_corrupt_xlsx_is_marked_failed(client: TestClient, user_id: int) -> None:
    # Passes the magic-byte check (it's a ZIP) but isn't a workbook
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("hello.txt", "not a spreadsheet")
    detail = upload(
        client,
        user_id,
        "fake.xlsx",
        buffer.getvalue(),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    assert detail["status"] == "failed"
    assert detail["error_message"]


def test_fake_parquet_is_rejected_by_real_s3_flow(
    client: TestClient, user_id: int
) -> None:
    body = b"city,population\nDurango,616000\n"
    init = client.post(
        "/api/uploads", json={"filename": "x.parquet", "size_bytes": len(body)}
    ).json()
    p = init["presigned"]
    sent = httpx.post(p["url"], data=p["fields"], files={"file": ("x", body, "")})
    assert sent.status_code == 204, sent.text
    resp = client.post(f"/api/uploads/{init['upload']['id']}/complete")
    assert resp.status_code == 422
    assert storage.stat(p["fields"]["key"]) is None  # the ranged GET + delete worked

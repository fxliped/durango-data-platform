"""Upload API with an in-memory fake S3 (moto). Processing is covered in tests/integration."""

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from moto import mock_aws
from sqlalchemy import event, update
from sqlalchemy.orm import Session

from durango.api import uploads
from durango.config import get_s3_settings
from durango.db import models
from durango.upload import processing, storage
from durango.worker import retry, tasks
from durango.worker.tasks import QueueUnavailable

BUCKET = "test-bucket"
CSV = b"city,population\nDurango,616000\nTorreon,720000\n"

AsUser = Callable[[str], dict[str, str]]


@pytest.fixture(autouse=True)
def fake_s3(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """In-memory S3 for every test in this file: no network needed."""
    monkeypatch.setenv("S3_BUCKET", BUCKET)
    monkeypatch.setenv("S3_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("S3_SECRET_ACCESS_KEY", "test")
    monkeypatch.setenv(
        "S3_ENDPOINT_URL", ""
    )  # empty -> boto3 uses AWS, which moto fakes
    get_s3_settings.cache_clear()
    storage.get_s3_client.cache_clear()
    with mock_aws():
        storage.get_s3_client().create_bucket(Bucket=BUCKET)
        yield
    get_s3_settings.cache_clear()
    storage.get_s3_client.cache_clear()


@pytest.fixture(autouse=True)
def queued(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Stand-in for the job queue: records the upload IDs sent to the worker."""
    jobs: list[int] = []
    monkeypatch.setattr(uploads, "enqueue_processing", jobs.append)
    return jobs


def init_upload(
    client: TestClient,
    user_id: int,
    filename: str = "cities.csv",
    size: int = len(CSV),
    **extra: Any,
) -> Any:
    resp = client.post(
        "/api/uploads",
        json={"filename": filename, "size_bytes": size, **extra},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def browser_upload(init: Any, body: bytes, content_type: str = "text/csv") -> None:
    """Stands in for the browser posting the file straight to S3."""
    storage.get_s3_client().put_object(
        Bucket=BUCKET,
        Key=init["presigned"]["fields"]["key"],
        Body=body,
        ContentType=content_type,
    )


def completed_upload(client: TestClient, user_id: int) -> Any:
    init = init_upload(client, user_id)
    browser_upload(init, CSV)
    assert (
        client.post(f"/api/uploads/{init['upload']['id']}/complete").status_code == 200
    )
    return init


# ---- init ----
def test_init_returns_presigned_post(client: TestClient, user_id: int) -> None:
    init = init_upload(client, user_id)
    assert init["upload"]["status"] == "pending"
    assert init["upload"]["title"] == "cities"  # defaults to the filename stem
    assert init["presigned"]["fields"]["Content-Type"] == "text/csv"
    assert init["presigned"]["fields"]["key"].startswith(f"raw/{user_id}/")


def test_init_keeps_custom_title_and_description(
    client: TestClient, user_id: int
) -> None:
    init = init_upload(
        client, user_id, title="Shelters Q4", description="Counts by region"
    )
    assert init["upload"]["title"] == "Shelters Q4"
    assert init["upload"]["description"] == "Counts by region"


@pytest.mark.parametrize(
    ("filename", "content_type"),
    [
        ("data.TSV", "text/tab-separated-values"),
        ("photo.jpg", "image/jpeg"),
        ("map.png", "image/png"),
        (
            "report.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
        ("sites.json", "application/json"),
        ("events.ndjson", "application/x-ndjson"),
        ("events.JSONL", "application/x-ndjson"),
        ("table.parquet", "application/vnd.apache.parquet"),
        ("cities.csv.gz", "application/gzip"),
        ("camps.tsv.GZ", "application/gzip"),
    ],
)
def test_init_detects_type_from_extension(
    client: TestClient, user_id: int, filename: str, content_type: str
) -> None:
    init = init_upload(client, user_id, filename=filename)
    assert init["presigned"]["fields"]["Content-Type"] == content_type


@pytest.mark.parametrize(
    ("filename", "title", "key_suffix"),
    [
        ("cities.csv.gz", "cities", ".csv.gz"),
        ("2024.q4.camps.TSV.gz", "2024.q4.camps", ".tsv.gz"),
        ("report.v2.xlsx", "report.v2", ".xlsx"),
    ],
)
def test_init_keeps_the_whole_double_suffix(
    client: TestClient, user_id: int, filename: str, title: str, key_suffix: str
) -> None:
    init = init_upload(client, user_id, filename=filename)
    assert init["upload"]["title"] == title
    # processing reads the format from this suffix, so ".gz" alone isn't enough
    assert init["presigned"]["fields"]["key"].endswith(key_suffix)


@pytest.mark.parametrize("filename", ["virus.exe", "archive.gz", "old.xls", "csv"])
def test_init_rejects_unsupported_type(
    client: TestClient, user_id: int, filename: str
) -> None:
    resp = client.post(
        "/api/uploads",
        json={"filename": filename, "size_bytes": 10},
    )
    assert resp.status_code == 415
    assert ".csv.gz" in resp.json()["detail"]  # tells the user what is allowed


def test_init_rejects_over_250_mb(client: TestClient, user_id: int) -> None:
    resp = client.post(
        "/api/uploads",
        json={"filename": "big.csv", "size_bytes": 251 * 1024 * 1024},
    )
    assert resp.status_code == 422


def test_init_unknown_workspace_is_404(client: TestClient, user_id: int) -> None:
    resp = client.post(
        "/api/uploads",
        json={"filename": "a.csv", "size_bytes": 10, "workspace_id": 999999},
    )
    assert resp.status_code == 404


def test_init_into_workspace(client: TestClient, user_id: int) -> None:
    ws = client.post("/api/workspaces", json={"name": "Floods"}).json()
    init = init_upload(client, user_id, workspace_id=ws["id"])
    assert init["upload"]["workspace_id"] == ws["id"]


def test_viewer_cannot_upload_to_workspace(
    client: TestClient, db: Session, user_id: int, as_user: AsUser
) -> None:
    ws = client.post("/api/workspaces", json={"name": "Floods"}).json()
    bob = client.get("/api/me", headers=as_user("bob")).json()
    db.add(
        models.WorkspaceMember(
            workspace_id=ws["id"], user_id=bob["id"], role=models.WorkspaceRole.VIEWER
        )
    )
    db.commit()
    resp = client.post(
        "/api/uploads",
        json={"filename": "a.csv", "size_bytes": 10, "workspace_id": ws["id"]},
        headers=as_user("bob"),
    )
    assert resp.status_code == 403


def test_uploads_need_sign_in(client: TestClient) -> None:
    resp = client.post(
        "/api/uploads",
        json={"filename": "a.csv", "size_bytes": 10},
        headers={"Authorization": ""},
    )
    assert resp.status_code == 401


# ---- complete ----
def test_complete_before_upload_is_409(
    client: TestClient, user_id: int, queued: list[int]
) -> None:
    init = init_upload(client, user_id)
    assert (
        client.post(f"/api/uploads/{init['upload']['id']}/complete").status_code == 409
    )
    assert queued == []


def test_complete_after_upload(client: TestClient, user_id: int) -> None:
    init = init_upload(client, user_id)
    browser_upload(init, CSV)
    resp = client.post(f"/api/uploads/{init['upload']['id']}/complete")
    assert resp.status_code == 200
    assert resp.json()["status"] == "processing"


def test_complete_queues_the_job_once_after_commit(
    client: TestClient, user_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The worker loads the row itself, so the job must be queued after the commit."""
    order: list[str] = []
    monkeypatch.setattr(
        uploads,
        "enqueue_processing",
        lambda upload_id: order.append(f"queue {upload_id}"),
    )

    def committed(session: Session) -> None:
        order.append("commit")

    event.listen(Session, "after_commit", committed)
    try:
        init = init_upload(client, user_id)
        browser_upload(init, CSV)
        order.clear()
        assert (
            client.post(f"/api/uploads/{init['upload']['id']}/complete").status_code
            == 200
        )
    finally:
        event.remove(Session, "after_commit", committed)
    assert order == ["commit", f"queue {init['upload']['id']}"]


def test_complete_when_queue_is_down_is_503_and_can_be_retried(
    client: TestClient, user_id: int, monkeypatch: pytest.MonkeyPatch, queued: list[int]
) -> None:
    init = init_upload(client, user_id)
    browser_upload(init, CSV)
    upload_id = init["upload"]["id"]

    def queue_down(upload_id: int) -> None:
        raise QueueUnavailable("Redis is down")

    monkeypatch.setattr(uploads, "enqueue_processing", queue_down)
    resp = client.post(f"/api/uploads/{upload_id}/complete")
    assert resp.status_code == 503
    # not stuck in "processing": the client can call complete again
    assert client.get(f"/api/uploads/{upload_id}").json()["status"] == "pending"

    monkeypatch.setattr(uploads, "enqueue_processing", queued.append)
    resp = client.post(f"/api/uploads/{upload_id}/complete")
    assert resp.status_code == 200
    assert resp.json()["status"] == "processing"
    assert queued == [upload_id]


def test_complete_twice_is_409(
    client: TestClient, user_id: int, queued: list[int]
) -> None:
    init = completed_upload(client, user_id)
    assert (
        client.post(f"/api/uploads/{init['upload']['id']}/complete").status_code == 409
    )
    assert queued == [init["upload"]["id"]]  # queued once, not twice


def test_concurrent_complete_queues_only_once(
    client: TestClient,
    user_id: int,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    queued: list[int],
) -> None:
    """Another `complete` wins between our status check and our transition: 409."""
    init = init_upload(client, user_id)
    browser_upload(init, CSV)
    upload_id = init["upload"]["id"]
    real_stat = storage.stat

    def stat_then_lose_the_race(key: str) -> Any:
        # The other request: its PENDING -> PROCESSING commits while we talk to S3
        db.execute(
            update(models.FileMetadata)
            .where(models.FileMetadata.id == upload_id)
            .values(status=models.DataStatus.PROCESSING)
        )
        db.commit()
        return real_stat(key)

    monkeypatch.setattr(storage, "stat", stat_then_lose_the_race)
    resp = client.post(f"/api/uploads/{upload_id}/complete")
    assert resp.status_code == 409
    assert queued == []  # the winner queues the job, not us


def test_size_mismatch_fails_and_deletes(client: TestClient, user_id: int) -> None:
    init = init_upload(client, user_id, size=5)  # declares 5 bytes, uploads more
    browser_upload(init, CSV)
    assert (
        client.post(f"/api/uploads/{init['upload']['id']}/complete").status_code == 422
    )
    assert storage.stat(init["presigned"]["fields"]["key"]) is None
    detail = client.get(f"/api/uploads/{init['upload']['id']}").json()
    assert detail["status"] == "failed"


def test_type_mismatch_fails(client: TestClient, user_id: int) -> None:
    init = init_upload(client, user_id)
    browser_upload(init, CSV, content_type="image/png")
    assert (
        client.post(f"/api/uploads/{init['upload']['id']}/complete").status_code == 422
    )


def test_complete_unknown_upload_is_404(client: TestClient) -> None:
    assert client.post("/api/uploads/999999/complete").status_code == 404


# ---- read ----
def test_get_upload_detail(client: TestClient, user_id: int) -> None:
    init = completed_upload(client, user_id)
    resp = client.get(f"/api/uploads/{init['upload']['id']}")
    assert resp.status_code == 200
    assert resp.json()["columns"] == []  # filled in by processing


def test_list_shows_your_uploads(client: TestClient, user_id: int) -> None:
    first = init_upload(client, user_id, filename="a.csv")
    second = init_upload(client, user_id, filename="b.csv")
    ids = [u["id"] for u in client.get("/api/uploads").json()]
    assert ids == [second["upload"]["id"], first["upload"]["id"]]  # newest first


def test_list_by_workspace(client: TestClient, user_id: int) -> None:
    ws = client.post("/api/workspaces", json={"name": "Floods"}).json()
    inside = init_upload(client, user_id, workspace_id=ws["id"])
    init_upload(client, user_id)  # not in the workspace
    ids = [u["id"] for u in client.get(f"/api/uploads?workspace_id={ws['id']}").json()]
    assert ids == [inside["upload"]["id"]]


def test_list_by_someone_elses_workspace_is_404(
    client: TestClient, as_user: AsUser
) -> None:
    ws = client.post("/api/workspaces", json={"name": "Bob's"}, headers=as_user("bob"))
    assert client.get(f"/api/uploads?workspace_id={ws.json()['id']}").status_code == 404


def test_other_users_cannot_see_your_upload(
    client: TestClient, user_id: int, as_user: AsUser
) -> None:
    init = completed_upload(client, user_id)
    upload_id = init["upload"]["id"]
    bob = as_user("bob")
    assert client.get(f"/api/uploads/{upload_id}", headers=bob).status_code == 404
    assert (
        client.get(f"/api/uploads/{upload_id}/download", headers=bob).status_code == 404
    )
    assert client.get("/api/uploads", headers=bob).json() == []


def test_workspace_members_see_shared_uploads(
    client: TestClient, db: Session, user_id: int, as_user: AsUser
) -> None:
    ws = client.post("/api/workspaces", json={"name": "Floods"}).json()
    init = init_upload(client, user_id, workspace_id=ws["id"])
    bob = client.get("/api/me", headers=as_user("bob")).json()
    db.add(models.WorkspaceMember(workspace_id=ws["id"], user_id=bob["id"]))
    db.commit()

    upload_id = init["upload"]["id"]
    assert (
        client.get(f"/api/uploads/{upload_id}", headers=as_user("bob")).status_code
        == 200
    )
    # ...but only the uploader can finish the upload
    resp = client.post(f"/api/uploads/{upload_id}/complete", headers=as_user("bob"))
    assert resp.status_code == 404


def test_download_link(client: TestClient, user_id: int) -> None:
    init = completed_upload(client, user_id)
    resp = client.get(f"/api/uploads/{init['upload']['id']}/download")
    assert resp.status_code == 200
    assert "X-Amz-Signature" in resp.json()["url"]


def test_download_before_upload_is_409(client: TestClient, user_id: int) -> None:
    init = init_upload(client, user_id)
    assert (
        client.get(f"/api/uploads/{init['upload']['id']}/download").status_code == 409
    )


def test_preview_not_ready_is_409(client: TestClient, user_id: int) -> None:
    init = completed_upload(client, user_id)  # still "processing" (job is stubbed out)
    assert client.get(f"/api/uploads/{init['upload']['id']}/preview").status_code == 409


def test_preview_limit_is_capped(client: TestClient, user_id: int) -> None:
    init = init_upload(client, user_id)
    resp = client.get(f"/api/uploads/{init['upload']['id']}/preview?limit=10000")
    assert resp.status_code == 422


# ---- processing (no S3 needed for these paths) ----
def processing_row(db: Session, user_id: int, key: str) -> models.FileMetadata:
    upload = models.FileMetadata(
        user_id=user_id,
        title="x",
        original_filename="x",
        content_type="application/octet-stream",
        size_bytes=1,
        storage_key=key,
        status=models.DataStatus.PROCESSING,
    )
    db.add(upload)
    db.commit()
    return upload


def test_image_is_handed_to_the_image_job(
    db: Session, user_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    jobs: list[int] = []
    monkeypatch.setattr(tasks, "enqueue_image_extraction", jobs.append)
    upload = processing_row(db, user_id, f"raw/{user_id}/abc.png")
    processing.process_upload(upload.id)
    db.refresh(upload)
    # still PROCESSING: extract_image only runs on PROCESSING uploads
    assert upload.status == models.DataStatus.PROCESSING
    assert jobs == [upload.id]


def test_image_job_queue_down_retries_processing(
    db: Session, user_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    def queue_down(upload_id: int) -> None:
        raise QueueUnavailable("Redis is down")

    monkeypatch.setattr(tasks, "enqueue_image_extraction", queue_down)
    upload = processing_row(db, user_id, f"raw/{user_id}/abc.png")
    with pytest.raises(QueueUnavailable) as err:
        processing.process_upload(upload.id)
    assert retry.is_transient(err.value)  # so the processing task retries
    db.refresh(upload)
    assert upload.status == models.DataStatus.PROCESSING


def test_unknown_stored_format_fails(db: Session, user_id: int) -> None:
    upload = processing_row(db, user_id, f"raw/{user_id}/abc.exe")
    processing.process_upload(upload.id)
    db.refresh(upload)
    assert upload.status == models.DataStatus.FAILED
    assert upload.error_message == "Unsupported file type"


# ---- content check (magic bytes) ----
XLSX = b"PK\x03\x04" + b"\x00" * 30
PARQUET = b"PAR1" + b"\x00" * 30 + b"PAR1"
GZIP = b"\x1f\x8b\x08\x00" + b"\x00" * 20
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 20
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 20


def complete_with(
    client: TestClient, user_id: int, filename: str, body: bytes
) -> tuple[Any, Any]:
    init = init_upload(client, user_id, filename=filename, size=len(body))
    browser_upload(init, body, init["presigned"]["fields"]["Content-Type"])
    return init, client.post(f"/api/uploads/{init['upload']['id']}/complete")


@pytest.mark.parametrize(
    ("filename", "body"),
    [
        ("report.xlsx", XLSX),
        ("table.parquet", PARQUET),
        ("cities.csv.gz", GZIP),
        ("camps.tsv.gz", GZIP),
        ("map.png", PNG),
        ("photo.jpg", JPEG),
        ("photo.webp", WEBP),
        ("sites.json", b'[{"a": 1}]'),  # text formats have no signature to check
        ("events.ndjson", b'{"a": 1}\n'),
    ],
)
def test_real_file_contents_are_accepted(
    client: TestClient, user_id: int, filename: str, body: bytes
) -> None:
    _, resp = complete_with(client, user_id, filename, body)
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "processing"


@pytest.mark.parametrize(
    ("filename", "body", "label"),
    [
        ("report.xlsx", b"MZ\x90\x00 an executable renamed", "Excel"),
        ("table.parquet", CSV, "Parquet"),
        ("cities.csv.gz", CSV, "CSV (gzip)"),  # named .gz but never compressed
        ("map.png", JPEG, "PNG"),
        ("photo.jpg", PNG, "JPEG"),
        ("photo.webp", b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 20, "WEBP"),
        ("tiny.png", b"\x89P", "PNG"),  # shorter than the signature
    ],
)
def test_fake_file_contents_fail_and_delete(
    client: TestClient, user_id: int, filename: str, body: bytes, label: str
) -> None:
    init, resp = complete_with(client, user_id, filename, body)
    assert resp.status_code == 422
    message = f"This file's contents are not a valid {label} file"
    assert resp.json()["detail"] == message
    assert storage.stat(init["presigned"]["fields"]["key"]) is None
    detail = client.get(f"/api/uploads/{init['upload']['id']}").json()
    assert detail["status"] == "failed"
    assert detail["error_message"] == message


def test_complete_with_unknown_stored_format_fails(
    client: TestClient, db: Session, user_id: int
) -> None:
    init = init_upload(client, user_id)
    browser_upload(init, CSV)
    upload = db.get(models.FileMetadata, init["upload"]["id"])
    assert upload is not None
    upload.storage_key = upload.storage_key.removesuffix(".csv") + ".exe"
    db.commit()
    storage.get_s3_client().copy_object(
        Bucket=BUCKET,
        Key=upload.storage_key,
        CopySource={"Bucket": BUCKET, "Key": init["presigned"]["fields"]["key"]},
    )
    resp = client.post(f"/api/uploads/{upload.id}/complete")
    assert resp.status_code == 422
    assert resp.json()["detail"] == "Unsupported file type"

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from moto import mock_aws

from durango.api import uploads
from durango.config import get_s3_settings
from durango.main import app
from durango.upload import storage

client = TestClient(app)
BUCKET = "test-bucket"
CSV = b"city,population\nDurango,616000\nTorreon,720000\n"


# monkeypatch allows us to replace a function, method, or class property with a mock version
@pytest.fixture(autouse=True)
def fake_s3(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """In memory S3 for every test"""
    monkeypatch.setenv("S3_BUCKET", BUCKET)
    monkeypatch.setenv("S3_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("S3_SECRET_ACCESS_KEY", "test")
    monkeypatch.setenv(
        "S3_ENDPOINT_URL", ""
    )  # empty -> boto3 uses AWS, which moto fakes
    get_s3_settings.cache_clear()
    storage.get_s3_client.cache_clear()
    monkeypatch.setattr(uploads, "process_upload", lambda upload_id: None)
    with mock_aws():
        storage.get_s3_client().create_bucket(Bucket=BUCKET)
        yield
    get_s3_settings.cache_clear()
    storage.get_s3_client.cache_clear()


@pytest.fixture
def user_id() -> int:
    name = f"test_{uuid.uuid4().hex[:8]}"
    resp = client.post(
        "api/users", json={"username": name, "email": f"{name}@example.com"}
    )
    assert resp.status_code == 201
    return int(resp.json()["id"])


def init_upload(
    user_id: int, filename: str = "cities.csv", size: int = len(CSV)
) -> Any:
    resp = client.post(
        "/api/uploads",
        json={"user_id": user_id, "filename": filename, "size_bytes": size},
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


def test_init_returns_presigned_post(user_id: int) -> None:
    init = init_upload(user_id)
    assert init["upload"]["status"] == "pending"
    assert init["presigned"]["fields"]["Content-Type"] == "text/csv"


def test_complete_before_upload_is_rejected(user_id: int) -> None:
    init = init_upload(user_id)
    assert (
        client.post(f"/api/uploads/{init['upload']['id']}/complete").status_code == 409
    )


def test_complete_after_upload(user_id: int) -> None:
    init = init_upload(user_id)
    browser_upload(init, CSV)
    resp = client.post(f"/api/uploads/{init['upload']['id']}/complete")
    assert resp.status_code == 200
    assert resp.json()["status"] == "processing"


def test_size_mismatch_fails_and_deletes(user_id: int) -> None:
    init = init_upload(user_id, size=5)
    browser_upload(init, CSV)
    assert (
        client.post(f"/api/uploads/{init['upload']['id']}/complete").status_code == 422
    )
    assert storage.stat(init["presigned"]["fields"]["key"]) is None


def test_rejects_unsupported_type(user_id: int) -> None:
    resp = client.post(
        "/api/uploads",
        json={"user_id": user_id, "filename": "virus.exe", "size_bytes": 10},
    )
    assert resp.status_code == 415


def test_rejects_over_250_mb(user_id: int) -> None:
    resp = client.post(
        "/api/uploads",
        json={
            "user_id": user_id,
            "filename": "big.csv",
            "size_bytes": 251 * 1024 * 1024,
        },
    )
    assert resp.status_code == 422


def test_download_link(user_id: int) -> None:
    init = init_upload(user_id)
    browser_upload(init, CSV)
    client.post(f"/api/uploads/{init['upload']['id']}/complete")
    resp = client.get(f"/api/uploads/{init['upload']['id']}/download")
    assert resp.status_code == 200
    assert "X-Amz-Signature" in resp.json()["url"]


def test_preview_not_read_is_409(user_id: int) -> None:
    init = init_upload(user_id)
    assert client.get(f"/api/uploads/{init['upload']['id']}/preview").status_code == 409


def test_preview_limit_is_capped(user_id: int) -> None:
    init = init_upload(user_id)
    # what does this signature mean, is this saying the preview is invalid here
    # what sends us to this preview url then?
    assert (
        client.get(
            f"/api/uploads/{init['upload']['id']}/preview?limit=10000"
        ).status_code
        == 422
    )


# why is this a needed test, is this something that CORS blocks?
def test_cors_allows_web_ui() -> None:
    resp = client.options(
        "/api/uploads",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert resp.headers["access-control-allow-origin"] == "http://localhost:5173"

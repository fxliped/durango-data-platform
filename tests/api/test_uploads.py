import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from durango.main import app
from durango.upload import storage

client = TestClient(app)


# monkeypatch allows us to replace a function, method, or class property with a mock version
@pytest.fixture(autouse=True)
def tmp_upload_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Write uploaded files to a temp folder, not the real uploads/ dir."""
    monkeypatch.setattr(storage, "UPLOAD_DIR", tmp_path)
    yield tmp_path


@pytest.fixture
def user_id() -> int:
    name = f"test_{uuid.uuid4().hex[:8]}"
    resp = client.post(
        "api/users", json={"username": name, "email": f"{name}@example.com"}
    )
    assert resp.status_code == 201
    return int(resp.json()["id"])


def test_upload_csv(user_id: int, tmp_upload_dir: Path) -> None:
    csv = b"city,population\nDurango,616000\nTorreon,720000\n"
    resp = client.post(
        "/api/uploads",
        data={"user_id": str(user_id)},
        files={"file": ("cities.csv", csv, "text/csv")},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["title"] == "cities"
    assert body["size_bytes"] == len(csv)
    assert body["status"] == "uploaded"
    assert len(list(tmp_upload_dir.rglob("*.csv"))) == 1


def test_upload_rejects_non_csv(user_id: int) -> None:
    resp = client.post(
        "api/uploads",
        data={"user_id": str(user_id)},
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert resp.status_code == 415


def test_upload_unknown_user() -> None:
    resp = client.post(
        "api/uploads",
        data={"user_id": "999999999"},
        files={"file": ("a.csv", b"a\n1\n", "text/csv")},
    )
    assert resp.status_code == 404

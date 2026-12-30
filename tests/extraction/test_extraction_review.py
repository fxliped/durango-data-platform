"""Review endpoints: who can see/correct/approve, 409s, and the Parquet rewrite."""

from collections.abc import Callable
from typing import Any

import duckdb
import pytest
from claude_fakes import NO_TABLE, TABLE, FakeClaude, reply
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from durango.db import models
from durango.extraction import pipeline, tables

pytestmark = pytest.mark.integration

AsUser = Callable[[str], dict[str, str]]
ImageUploadFactory = Callable[..., models.FileMetadata]


@pytest.fixture
def team(client: TestClient, db: Session, as_user: AsUser) -> dict[str, Any]:
    """Ada owns a workspace; Bob edits, Carol views, Dave isn't a member."""
    ws = client.post("/api/workspaces", json={"name": "Floods"}).json()
    people: dict[str, Any] = {"workspace_id": ws["id"]}
    for name, role in [
        ("bob", models.WorkspaceRole.EDITOR),
        ("carol", models.WorkspaceRole.VIEWER),
        ("dave", None),
    ]:
        me = client.get("/api/me", headers=as_user(name)).json()
        people[name] = me["id"]
        if role is not None:
            db.add(
                models.WorkspaceMember(
                    workspace_id=ws["id"], user_id=me["id"], role=role
                )
            )
    db.commit()
    return people


@pytest.fixture
def reviewed_upload(
    user_id: int,
    team: dict[str, Any],
    image_upload: ImageUploadFactory,
    fake_claude: FakeClaude,
    ai_enabled: Callable[[bool], None],
) -> int:
    """An upload in Ada's workspace whose table waits for review."""
    ai_enabled(True)
    fake_claude.outcomes = [reply(TABLE)]
    upload = image_upload(user_id, workspace_id=team["workspace_id"])
    pipeline.extract_image(upload.id)
    return upload.id


def url(upload_id: int, suffix: str = "") -> str:
    return f"/api/uploads/{upload_id}/extraction{suffix}"


CORRECTED = {
    "columns": ["family", "people", "kits"],
    "rows": [["Gómez", "5", "2"], ["Ruiz", "3", "2"], ["Peña", "4", ""]],
}


def test_get_returns_description_table_and_flags(
    client: TestClient, reviewed_upload: int
) -> None:
    resp = client.get(url(reviewed_upload))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "needs_review"
    assert body["review_status"] == "pending"
    assert body["description"] == TABLE.description
    assert body["tags"] == TABLE.tags
    assert body["columns"] == ["family", "people", "kits"]
    assert body["rows"] == [["Gómez", "5", "2"], ["Ruiz", "3", "1"]]
    assert body["low_confidence_cells"] == [{"row": 1, "column": 2}]
    assert body["model"] == "claude-opus-5-6"


@pytest.mark.parametrize(
    ("who", "get", "write"),
    [("bob", 200, 200), ("carol", 200, 403), ("dave", 404, 404)],
)
def test_permissions(
    client: TestClient,
    as_user: AsUser,
    reviewed_upload: int,
    who: str,
    get: int,
    write: int,
) -> None:
    headers = as_user(who)
    assert client.get(url(reviewed_upload), headers=headers).status_code == get
    put = client.put(url(reviewed_upload), json=CORRECTED, headers=headers)
    assert put.status_code == write
    approve = client.post(url(reviewed_upload, "/approve"), headers=headers)
    assert approve.status_code == write


def test_put_rewrites_parquet_and_clears_edited_flags(
    client: TestClient, db: Session, reviewed_upload: int
) -> None:
    resp = client.put(url(reviewed_upload), json=CORRECTED)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["rows"] == CORRECTED["rows"]
    assert body["low_confidence_cells"] == []  # the flagged "1" was changed to "2"
    assert body["status"] == "needs_review"  # still needs an explicit approve

    upload = db.get(models.FileMetadata, reviewed_upload)
    assert upload is not None
    db.refresh(upload)
    assert upload.row_count == 3
    assert [(c.name, c.null_count) for c in upload.columns] == [
        ("family", 0),
        ("people", 0),
        ("kits", 1),
    ]
    assert upload.processed_key is not None
    assert tables.read_table(upload.processed_key)[1] == CORRECTED["rows"]


def test_put_keeps_flags_on_untouched_cells(
    client: TestClient, reviewed_upload: int
) -> None:
    same = {"columns": TABLE.table.columns, "rows": TABLE.table.rows}
    body = client.put(url(reviewed_upload), json=same).json()
    assert body["low_confidence_cells"] == [{"row": 1, "column": 2}]
    fewer = {"columns": TABLE.table.columns, "rows": TABLE.table.rows[:1]}
    body = client.put(url(reviewed_upload), json=fewer).json()
    assert body["low_confidence_cells"] == []  # the flagged row was deleted


@pytest.mark.parametrize(
    "payload",
    [
        {"columns": ["a", "A"], "rows": []},
        {"columns": ["a", " "], "rows": []},
        {"columns": ["a", "b"], "rows": [["only one"]]},
        {"columns": [], "rows": []},
    ],
    ids=["duplicate", "blank", "ragged", "no-columns"],
)
def test_put_rejects_bad_tables(
    client: TestClient, reviewed_upload: int, payload: dict[str, Any]
) -> None:
    assert client.put(url(reviewed_upload), json=payload).status_code == 422


def test_put_storage_failure_is_503(
    client: TestClient, reviewed_upload: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: object) -> None:
        raise duckdb.IOException("S3 down")

    monkeypatch.setattr(tables, "write_table", broken)
    assert client.put(url(reviewed_upload), json=CORRECTED).status_code == 503


def test_approve_makes_it_ready_data(
    client: TestClient, user_id: int, reviewed_upload: int
) -> None:
    resp = client.post(url(reviewed_upload, "/approve"))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "ready"
    assert body["review_status"] == "approved"
    assert body["reviewed_by"] == user_id
    assert body["reviewed_at"] is not None
    # now it's ordinary data: previewable like a CSV upload
    preview = client.get(f"/api/uploads/{reviewed_upload}/preview").json()
    assert preview["rows"][0] == ["Gómez", 5, 2]

    # and it can't be edited or approved again
    assert client.post(url(reviewed_upload, "/approve")).status_code == 409
    assert client.put(url(reviewed_upload), json=CORRECTED).status_code == 409


def test_editor_can_approve(
    client: TestClient, as_user: AsUser, team: dict[str, Any], reviewed_upload: int
) -> None:
    body = client.post(url(reviewed_upload, "/approve"), headers=as_user("bob")).json()
    assert body["reviewed_by"] == team["bob"]


def test_description_only_is_readable_but_not_reviewable(
    client: TestClient,
    user_id: int,
    image_upload: ImageUploadFactory,
    fake_claude: FakeClaude,
    ai_enabled: Callable[[bool], None],
) -> None:
    ai_enabled(True)
    fake_claude.outcomes = [reply(NO_TABLE)]
    upload = image_upload(user_id)
    pipeline.extract_image(upload.id)
    body = client.get(url(upload.id)).json()
    assert body["has_table"] is False
    assert body["columns"] == [] and body["rows"] == []
    assert client.post(url(upload.id, "/approve")).status_code == 409


def test_upload_without_extraction_is_404(
    client: TestClient, user_id: int, image_upload: ImageUploadFactory
) -> None:
    upload = image_upload(user_id)
    assert client.get(url(upload.id)).status_code == 404

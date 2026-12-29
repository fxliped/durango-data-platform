from collections.abc import Callable

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from durango.db import models

AsUser = Callable[[str], dict[str, str]]


def test_create_workspace_makes_you_owner(
    client: TestClient, db: Session, user_id: int
) -> None:
    resp = client.post("/api/workspaces", json={"name": "Flood response"})
    assert resp.status_code == 201
    assert resp.json()["owner_id"] == user_id

    member = db.get(models.WorkspaceMember, (resp.json()["id"], user_id))
    assert member is not None
    assert member.role == models.WorkspaceRole.OWNER


def test_list_shows_only_your_workspaces(client: TestClient, as_user: AsUser) -> None:
    client.post("/api/workspaces", json={"name": "Mine"})
    client.post("/api/workspaces", json={"name": "Bob's"}, headers=as_user("bob"))
    names = [w["name"] for w in client.get("/api/workspaces").json()]
    assert names == ["Mine"]


def test_get_workspace(client: TestClient) -> None:
    created = client.post("/api/workspaces", json={"name": "Shelters"}).json()
    resp = client.get(f"/api/workspaces/{created['id']}")
    assert resp.status_code == 200
    assert resp.json()["name"] == "Shelters"


def test_non_member_gets_404(client: TestClient, as_user: AsUser) -> None:
    created = client.post("/api/workspaces", json={"name": "Private"}).json()
    resp = client.get(f"/api/workspaces/{created['id']}", headers=as_user("bob"))
    assert resp.status_code == 404


def test_get_missing_workspace_is_404(client: TestClient) -> None:
    assert client.get("/api/workspaces/999999").status_code == 404


def test_create_workspace_empty_name_is_422(client: TestClient) -> None:
    assert client.post("/api/workspaces", json={"name": ""}).status_code == 422


def test_workspaces_need_sign_in(client: TestClient) -> None:
    assert (
        client.get("/api/workspaces", headers={"Authorization": ""}).status_code == 401
    )

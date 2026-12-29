from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from durango.api.auth import CurrentUser
from durango.api.deps import DbSession
from durango.db import models
from durango.db.schemas import WorkspaceCreate, WorkspaceRead

router = APIRouter(prefix="/api/workspaces", tags=["workspaces"])


def get_membership(
    db: DbSession, workspace_id: int, user: models.User
) -> models.WorkspaceMember:
    """The user's membership in a workspace, or 404.

    404 rather than 403 for non-members: don't reveal which workspace ids exist.
    """
    member = db.get(models.WorkspaceMember, (workspace_id, user.id))
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    return member


@router.get("", response_model=list[WorkspaceRead])
def list_workspaces(db: DbSession, user: CurrentUser) -> list[models.Workspace]:
    statement = (
        select(models.Workspace)
        .join(models.WorkspaceMember)
        .where(models.WorkspaceMember.user_id == user.id)
        .order_by(models.Workspace.created_at.desc())
    )
    return list(db.scalars(statement))


@router.post("", response_model=WorkspaceRead, status_code=status.HTTP_201_CREATED)
def create_workspace(
    body: WorkspaceCreate, db: DbSession, user: CurrentUser
) -> models.Workspace:
    workspace = models.Workspace(name=body.name, owner_id=user.id)
    workspace.members.append(
        models.WorkspaceMember(user_id=user.id, role=models.WorkspaceRole.OWNER)
    )
    db.add(workspace)
    db.commit()
    db.refresh(workspace)
    return workspace


@router.get("/{workspace_id}", response_model=WorkspaceRead)
def get_workspace(
    workspace_id: int, db: DbSession, user: CurrentUser
) -> models.Workspace:
    return get_membership(db, workspace_id, user).workspace

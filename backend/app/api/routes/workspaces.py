import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, DbSession, require_workspace_role
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember, WorkspaceRole
from app.schemas.workspace import (
    MemberAddRequest,
    MemberResponse,
    MemberUpdateRequest,
    WorkspaceCreate,
    WorkspaceResponse,
    WorkspaceUpdate,
)

router = APIRouter(prefix="/workspaces", tags=["workspaces"])

ViewerMember = Annotated[WorkspaceMember, Depends(require_workspace_role(WorkspaceRole.VIEWER))]
OwnerMember = Annotated[WorkspaceMember, Depends(require_workspace_role(WorkspaceRole.OWNER))]


async def _owner_count(db: AsyncSession, workspace_id: uuid.UUID) -> int:
    stmt = select(func.count()).select_from(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id,
        WorkspaceMember.role == WorkspaceRole.OWNER,
    )
    return int((await db.execute(stmt)).scalar_one())


@router.get("", response_model=list[WorkspaceResponse])
async def list_workspaces(
    current_user: CurrentUser,
    db: DbSession,
) -> list[WorkspaceResponse]:
    """List all workspaces the current user belongs to, along with their role."""
    stmt = (
        select(Workspace, WorkspaceMember.role)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == current_user.id)
        .order_by(Workspace.created_at.asc())
    )
    rows = (await db.execute(stmt)).all()
    return [
        WorkspaceResponse(
            id=ws.id,
            name=ws.name,
            created_by=ws.created_by,
            created_at=ws.created_at,
            role=role,
        )
        for ws, role in rows
    ]


@router.post("", response_model=WorkspaceResponse, status_code=status.HTTP_201_CREATED)
async def create_workspace(
    payload: WorkspaceCreate,
    current_user: CurrentUser,
    db: DbSession,
) -> WorkspaceResponse:
    """Create a new workspace and assign the creator as Owner."""
    workspace = Workspace(name=payload.name.strip(), created_by=current_user.id)
    db.add(workspace)
    await db.flush()

    db.add(
        WorkspaceMember(
            workspace_id=workspace.id,
            user_id=current_user.id,
            role=WorkspaceRole.OWNER,
        )
    )
    await db.commit()
    await db.refresh(workspace)
    return WorkspaceResponse(
        id=workspace.id,
        name=workspace.name,
        created_by=workspace.created_by,
        created_at=workspace.created_at,
        role=WorkspaceRole.OWNER,
    )


@router.get("/{workspace_id}", response_model=WorkspaceResponse)
async def get_workspace(
    workspace_id: uuid.UUID,
    member: ViewerMember,
    db: DbSession,
) -> WorkspaceResponse:
    """Retrieve a single workspace (requires Viewer role or higher)."""
    workspace = await db.get(Workspace, workspace_id)
    if workspace is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    return WorkspaceResponse(
        id=workspace.id,
        name=workspace.name,
        created_by=workspace.created_by,
        created_at=workspace.created_at,
        role=member.role,
    )


@router.patch("/{workspace_id}", response_model=WorkspaceResponse)
async def update_workspace(
    workspace_id: uuid.UUID,
    payload: WorkspaceUpdate,
    member: OwnerMember,
    db: DbSession,
) -> WorkspaceResponse:
    """Rename a workspace (Owner only)."""
    workspace = await db.get(Workspace, workspace_id)
    if workspace is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    workspace.name = payload.name.strip()
    await db.commit()
    await db.refresh(workspace)
    return WorkspaceResponse(
        id=workspace.id,
        name=workspace.name,
        created_by=workspace.created_by,
        created_at=workspace.created_at,
        role=member.role,
    )


@router.delete("/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_workspace(
    workspace_id: uuid.UUID,
    _: OwnerMember,
    db: DbSession,
) -> None:
    """Delete a workspace and cascade memberships (Owner only)."""
    workspace = await db.get(Workspace, workspace_id)
    if workspace is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    await db.delete(workspace)
    await db.commit()


@router.get("/{workspace_id}/members", response_model=list[MemberResponse])
async def list_members(
    workspace_id: uuid.UUID,
    _: ViewerMember,
    db: DbSession,
) -> list[MemberResponse]:
    """List all members and roles in a workspace (Viewer+ only)."""
    stmt = (
        select(WorkspaceMember, User)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == workspace_id)
        .order_by(WorkspaceMember.created_at.asc())
    )
    rows = (await db.execute(stmt)).all()
    return [
        MemberResponse(
            user_id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=membership.role,
            created_at=membership.created_at,
        )
        for membership, user in rows
    ]


@router.post(
    "/{workspace_id}/members",
    response_model=MemberResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_member(
    workspace_id: uuid.UUID,
    payload: MemberAddRequest,
    _: OwnerMember,
    db: DbSession,
) -> MemberResponse:
    """Add an existing user to a workspace with a specified role (Owner only)."""
    email = payload.email.lower()
    target_user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if target_user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    existing = await db.get(WorkspaceMember, (workspace_id, target_user.id))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User is already a member of this workspace",
        )

    membership = WorkspaceMember(
        workspace_id=workspace_id,
        user_id=target_user.id,
        role=payload.role,
    )
    db.add(membership)
    await db.commit()
    await db.refresh(membership)
    return MemberResponse(
        user_id=target_user.id,
        email=target_user.email,
        full_name=target_user.full_name,
        role=membership.role,
        created_at=membership.created_at,
    )


@router.patch("/{workspace_id}/members/{user_id}", response_model=MemberResponse)
async def update_member_role(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    payload: MemberUpdateRequest,
    _: OwnerMember,
    db: DbSession,
) -> MemberResponse:
    """Update a member's role (Owner only; cannot demote the last Owner)."""
    membership = await db.get(WorkspaceMember, (workspace_id, user_id))
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")

    if (
        membership.role == WorkspaceRole.OWNER
        and payload.role != WorkspaceRole.OWNER
        and await _owner_count(db, workspace_id) <= 1
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Workspace must have at least one owner",
        )

    membership.role = payload.role
    await db.commit()
    await db.refresh(membership)
    user = await db.get(User, user_id)
    assert user is not None
    return MemberResponse(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=membership.role,
        created_at=membership.created_at,
    )


@router.delete("/{workspace_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    _: OwnerMember,
    db: DbSession,
) -> None:
    """Remove a member from a workspace (Owner only; cannot remove the last Owner)."""
    membership = await db.get(WorkspaceMember, (workspace_id, user_id))
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")

    if membership.role == WorkspaceRole.OWNER and await _owner_count(db, workspace_id) <= 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Workspace must have at least one owner",
        )

    await db.delete(membership)
    await db.commit()

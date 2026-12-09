import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import require_workspace_role
from app.models.workspace import WorkspaceMember, WorkspaceRole
from app.schemas.search import SearchRequest, SearchResponse
from app.services.search import hybrid_search

router = APIRouter(prefix="/workspaces/{workspace_id}/search", tags=["search"])

ViewerMember = Annotated[WorkspaceMember, Depends(require_workspace_role(WorkspaceRole.VIEWER))]


@router.post("", response_model=SearchResponse)
async def search_workspace(
    workspace_id: uuid.UUID,
    payload: SearchRequest,
    _: ViewerMember,
) -> SearchResponse:
    """Run hybrid dense + sparse RRF retrieval across workspace documents without calling an LLM."""
    return await hybrid_search(
        workspace_id=workspace_id,
        query=payload.query,
        document_ids=payload.document_ids,
        top_k=payload.top_k,
        mode=payload.mode,
    )

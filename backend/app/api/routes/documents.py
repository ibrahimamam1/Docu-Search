import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, DbSession, require_workspace_role
from app.core.config import get_settings
from app.models.document import Document, DocumentStatus
from app.models.workspace import WorkspaceMember, WorkspaceRole
from app.schemas.document import (
    DocumentResponse,
    PresignedViewResponse,
    UploadInitRequest,
    UploadInitResponse,
)
from app.services.storage import ObjectStorageService, build_object_key, get_storage_service

router = APIRouter(prefix="/workspaces/{workspace_id}/documents", tags=["documents"])
settings = get_settings()

ALLOWED_MIME_TYPES = {
    "application/pdf",
    "text/markdown",
    "text/x-markdown",
    "text/plain",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

ViewerMember = Annotated[WorkspaceMember, Depends(require_workspace_role(WorkspaceRole.VIEWER))]
EditorMember = Annotated[WorkspaceMember, Depends(require_workspace_role(WorkspaceRole.EDITOR))]
StorageDep = Annotated[ObjectStorageService, Depends(get_storage_service)]


async def _get_workspace_document(
    db: AsyncSession, workspace_id: uuid.UUID, document_id: uuid.UUID
) -> Document:
    stmt = select(Document).where(
        Document.id == document_id,
        Document.workspace_id == workspace_id,
    )
    doc = (await db.execute(stmt)).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    return doc


@router.post("/upload-init", response_model=UploadInitResponse)
async def initiate_upload(
    workspace_id: uuid.UUID,
    payload: UploadInitRequest,
    _: EditorMember,
    current_user: CurrentUser,
    db: DbSession,
    storage: StorageDep,
) -> UploadInitResponse:
    """Validate file metadata, check SHA-256 duplicates, and issue a presigned PUT URL."""
    if payload.mime_type not in ALLOWED_MIME_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Unsupported MIME type: {payload.mime_type}",
        )
    if payload.file_size > settings.MAX_UPLOAD_SIZE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File exceeds maximum size of {settings.MAX_UPLOAD_SIZE_BYTES} bytes",
        )

    sha256_hex = payload.sha256.lower()
    dup_stmt = select(Document).where(
        Document.workspace_id == workspace_id,
        Document.sha256 == sha256_hex,
        Document.status != DocumentStatus.FAILED,
    )
    existing = (await db.execute(dup_stmt)).scalar_one_or_none()
    if existing is not None:
        return UploadInitResponse(
            duplicate=True,
            document=DocumentResponse.model_validate(existing),
        )

    doc_id = uuid.uuid4()
    object_key = build_object_key(workspace_id, doc_id, payload.filename)
    doc = Document(
        id=doc_id,
        workspace_id=workspace_id,
        uploaded_by=current_user.id,
        filename=payload.filename.strip(),
        mime_type=payload.mime_type,
        file_size=payload.file_size,
        sha256=sha256_hex,
        object_key=object_key,
        status=DocumentStatus.PENDING,
    )
    db.add(doc)
    await db.commit()
    await db.refresh(doc)

    upload_url = storage.create_presigned_put_url(
        object_key=doc.object_key,
        content_type=doc.mime_type,
        content_length=doc.file_size,
    )
    return UploadInitResponse(
        duplicate=False,
        document=DocumentResponse.model_validate(doc),
        upload_url=upload_url,
        upload_headers={
            "Content-Type": doc.mime_type,
        },
    )


@router.post("/{document_id}/upload-complete", response_model=DocumentResponse)
async def complete_upload(
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    _: EditorMember,
    db: DbSession,
    storage: StorageDep,
) -> DocumentResponse:
    """Verify the object arrived in storage and transition the document to QUEUED."""
    doc = await _get_workspace_document(db, workspace_id, document_id)
    if doc.status != DocumentStatus.PENDING:
        return DocumentResponse.model_validate(doc)

    obj_info = await storage.head_object(doc.object_key)
    if obj_info is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded object not found in storage",
        )
    if obj_info.size != doc.file_size:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Uploaded file size ({obj_info.size}) does not match expected ({doc.file_size})",
        )

    doc.status = DocumentStatus.QUEUED
    await db.commit()
    await db.refresh(doc)
    return DocumentResponse.model_validate(doc)


@router.get("", response_model=list[DocumentResponse])
async def list_documents(
    workspace_id: uuid.UUID,
    _: ViewerMember,
    db: DbSession,
    status_filter: Annotated[DocumentStatus | None, Query(alias="status")] = None,
    q: str | None = None,
) -> list[DocumentResponse]:
    """List documents in a workspace with optional status and filename filters."""
    stmt = select(Document).where(Document.workspace_id == workspace_id)
    if status_filter is not None:
        stmt = stmt.where(Document.status == status_filter)
    if q:
        stmt = stmt.where(Document.filename.ilike(f"%{q.strip()}%"))
    stmt = stmt.order_by(Document.created_at.desc())

    docs = (await db.execute(stmt)).scalars().all()
    return [DocumentResponse.model_validate(doc) for doc in docs]


@router.get("/{document_id}", response_model=DocumentResponse)
async def get_document(
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    _: ViewerMember,
    db: DbSession,
) -> DocumentResponse:
    """Fetch metadata for a single document inside the workspace."""
    doc = await _get_workspace_document(db, workspace_id, document_id)
    return DocumentResponse.model_validate(doc)


@router.get("/{document_id}/view-url", response_model=PresignedViewResponse)
async def get_view_url(
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    _: ViewerMember,
    db: DbSession,
    storage: StorageDep,
) -> PresignedViewResponse:
    """Generate a short-lived presigned GET URL so clients fetch binaries directly from S3/MinIO."""
    doc = await _get_workspace_document(db, workspace_id, document_id)
    return PresignedViewResponse(
        url=storage.create_presigned_get_url(doc.object_key),
        expires_in=settings.PRESIGNED_GET_TTL_SECONDS,
    )


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    _: EditorMember,
    db: DbSession,
    storage: StorageDep,
) -> None:
    """Delete a document from Object Storage and the database."""
    doc = await _get_workspace_document(db, workspace_id, document_id)
    await storage.delete_object(doc.object_key)
    await db.delete(doc)
    await db.commit()

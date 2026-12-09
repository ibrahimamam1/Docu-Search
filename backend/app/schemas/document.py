import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.document import DocumentStatus


class UploadInitRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    mime_type: str = Field(min_length=1, max_length=127)
    file_size: int = Field(gt=0)
    sha256: str = Field(pattern=r"^[A-Fa-f0-9]{64}$")


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    uploaded_by: uuid.UUID | None
    filename: str
    mime_type: str
    file_size: int
    sha256: str
    page_count: int | None
    status: DocumentStatus
    error_message: str | None
    created_at: datetime
    updated_at: datetime


class UploadInitResponse(BaseModel):
    duplicate: bool
    document: DocumentResponse
    upload_url: str | None = None
    upload_headers: dict[str, str] = Field(default_factory=dict)


class PresignedViewResponse(BaseModel):
    url: str
    expires_in: int

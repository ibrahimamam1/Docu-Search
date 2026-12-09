import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.chat import MessageRole
from app.schemas.search import BBoxItem


class ChatSessionCreate(BaseModel):
    title: str = Field(default="New Conversation", min_length=1, max_length=255)


class ChatSessionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    user_id: uuid.UUID | None
    title: str
    created_at: datetime
    updated_at: datetime


class CitationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    citation_index: int
    chunk_id: uuid.UUID | None
    document_id: uuid.UUID
    filename: str
    page_number: int
    section_heading: str | None
    excerpt: str
    bboxes: list[BBoxItem]


class ChatMessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    session_id: uuid.UUID
    role: MessageRole
    content: str
    prompt_tokens: int | None
    completion_tokens: int | None
    ttft_ms: float | None
    latency_ms: float | None
    feedback: int | None
    citation_accurate: bool | None
    created_at: datetime
    citations: list[CitationResponse] = Field(default_factory=list)


class ChatStreamRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    session_id: uuid.UUID | None = None
    document_ids: list[uuid.UUID] | None = None
    top_k: int = Field(default=6, ge=1, le=20)


class MessageFeedbackRequest(BaseModel):
    feedback: int = Field(ge=-1, le=1)
    citation_accurate: bool | None = None

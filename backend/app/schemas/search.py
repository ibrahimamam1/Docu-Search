import uuid
from enum import Enum

from pydantic import BaseModel, Field


class SearchMode(str, Enum):
    HYBRID = "hybrid"
    VECTOR = "vector"
    LEXICAL = "lexical"


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    document_ids: list[uuid.UUID] | None = None
    top_k: int = Field(default=8, ge=1, le=50)
    mode: SearchMode = SearchMode.HYBRID


class BBoxItem(BaseModel):
    page: int
    x: float
    y: float
    w: float
    h: float


class SearchResultItem(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    filename: str
    page_number: int
    section_heading: str | None
    raw_text: str
    bboxes: list[BBoxItem]
    dense_score: float | None = None
    sparse_score: float | None = None
    rrf_score: float


class SearchResponse(BaseModel):
    query: str
    mode: SearchMode
    latency_ms: float
    results: list[SearchResultItem]

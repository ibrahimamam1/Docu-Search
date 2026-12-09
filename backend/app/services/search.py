import asyncio
import re
import time
import uuid
from dataclasses import dataclass

from sqlalchemy import func, select

from app.core.db import AsyncSessionLocal
from app.models.chunk import DocumentChunk
from app.models.document import Document, DocumentStatus
from app.schemas.search import BBoxItem, SearchMode, SearchResponse, SearchResultItem
from app.services.embeddings import EmbeddingProvider, get_embedding_provider

RRF_K = 60
CANDIDATE_LIMIT = 40
_LEXICAL_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "do", "does", "for", "from",
    "how", "in", "is", "it", "of", "on", "or", "that", "the", "this", "to", "what",
    "when", "where", "which", "who", "why", "with",
}


@dataclass
class _CandidateChunk:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    filename: str
    page_number: int
    section_heading: str | None
    raw_text: str
    bboxes: list[dict[str, float | int]]
    dense_rank: int | None = None
    dense_score: float | None = None
    sparse_rank: int | None = None
    sparse_score: float | None = None


def _base_scope_conditions(
    workspace_id: uuid.UUID,
    document_ids: list[uuid.UUID] | None,
) -> list:
    conditions = [
        DocumentChunk.workspace_id == workspace_id,
        Document.workspace_id == workspace_id,
        Document.status == DocumentStatus.READY,
    ]
    if document_ids:
        conditions.append(DocumentChunk.document_id.in_(document_ids))
    return conditions


async def _dense_pass(
    workspace_id: uuid.UUID,
    query_vector: list[float],
    document_ids: list[uuid.UUID] | None,
    limit: int = CANDIDATE_LIMIT,
) -> list[tuple[DocumentChunk, str, float]]:
    """Retrieve top candidates by pgvector cosine similarity in an isolated session."""
    distance_expr = DocumentChunk.embedding.cosine_distance(query_vector)
    stmt = (
        select(DocumentChunk, Document.filename, (1.0 - distance_expr).label("similarity"))
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(*_base_scope_conditions(workspace_id, document_ids))
        .order_by(distance_expr.asc())
        .limit(limit)
    )
    async with AsyncSessionLocal() as session:
        rows = (await session.execute(stmt)).all()
    return [(chunk, filename, float(sim)) for chunk, filename, sim in rows]


def _build_or_websearch_query(query: str) -> str:
    """Convert natural language queries into OR-joined terms for high-recall lexical search."""
    tokens = [
        t for t in _LEXICAL_TOKEN_RE.findall(query) if t.lower() not in _STOPWORDS
    ]
    if not tokens:
        tokens = _LEXICAL_TOKEN_RE.findall(query)
    # Deduplicate while preserving order; websearch_to_tsquery safely parses 'A OR B OR C'.
    unique_tokens = list(dict.fromkeys(tokens))[:16]
    return " OR ".join(unique_tokens) if unique_tokens else query


async def _sparse_pass(
    workspace_id: uuid.UUID,
    query: str,
    document_ids: list[uuid.UUID] | None,
    limit: int = CANDIDATE_LIMIT,
) -> list[tuple[DocumentChunk, str, float]]:
    """Retrieve top candidates by PostgreSQL full-text lexical ranking (ts_rank_cd)."""
    or_query = _build_or_websearch_query(query)
    ts_query = func.websearch_to_tsquery("english", or_query)
    rank_expr = func.ts_rank_cd(DocumentChunk.search_vector, ts_query)
    stmt = (
        select(DocumentChunk, Document.filename, rank_expr.label("lex_score"))
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(
            *_base_scope_conditions(workspace_id, document_ids),
            DocumentChunk.search_vector.op("@@")(ts_query),
        )
        .order_by(rank_expr.desc())
        .limit(limit)
    )
    async with AsyncSessionLocal() as session:
        rows = (await session.execute(stmt)).all()
    return [(chunk, filename, float(score)) for chunk, filename, score in rows]


def fuse_rrf(
    dense_hits: list[tuple[DocumentChunk, str, float]],
    sparse_hits: list[tuple[DocumentChunk, str, float]],
    *,
    top_k: int,
    k: int = RRF_K,
) -> list[SearchResultItem]:
    """Combine dense and sparse ranked lists using Reciprocal Rank Fusion (RRF)."""
    merged: dict[uuid.UUID, _CandidateChunk] = {}

    for rank, (chunk, filename, score) in enumerate(dense_hits, start=1):
        entry = merged.get(chunk.id)
        if entry is None:
            entry = _CandidateChunk(
                chunk_id=chunk.id,
                document_id=chunk.document_id,
                filename=filename,
                page_number=chunk.page_number,
                section_heading=chunk.section_heading,
                raw_text=chunk.raw_text,
                bboxes=chunk.bboxes,
            )
            merged[chunk.id] = entry
        entry.dense_rank = rank
        entry.dense_score = score

    for rank, (chunk, filename, score) in enumerate(sparse_hits, start=1):
        entry = merged.get(chunk.id)
        if entry is None:
            entry = _CandidateChunk(
                chunk_id=chunk.id,
                document_id=chunk.document_id,
                filename=filename,
                page_number=chunk.page_number,
                section_heading=chunk.section_heading,
                raw_text=chunk.raw_text,
                bboxes=chunk.bboxes,
            )
            merged[chunk.id] = entry
        entry.sparse_rank = rank
        entry.sparse_score = score

    scored: list[tuple[float, _CandidateChunk]] = []
    for entry in merged.values():
        rrf_score = 0.0
        if entry.dense_rank is not None:
            rrf_score += 1.0 / (k + entry.dense_rank)
        if entry.sparse_rank is not None:
            rrf_score += 1.0 / (k + entry.sparse_rank)
        scored.append((rrf_score, entry))

    scored.sort(key=lambda item: item[0], reverse=True)

    results: list[SearchResultItem] = []
    for rrf_score, entry in scored[:top_k]:
        results.append(
            SearchResultItem(
                chunk_id=entry.chunk_id,
                document_id=entry.document_id,
                filename=entry.filename,
                page_number=entry.page_number,
                section_heading=entry.section_heading,
                raw_text=entry.raw_text,
                bboxes=[BBoxItem(**b) for b in entry.bboxes],
                dense_score=entry.dense_score,
                sparse_score=entry.sparse_score,
                rrf_score=round(rrf_score, 6),
            )
        )
    return results


async def hybrid_search(
    *,
    workspace_id: uuid.UUID,
    query: str,
    document_ids: list[uuid.UUID] | None = None,
    top_k: int = 8,
    mode: SearchMode = SearchMode.HYBRID,
    embedder: EmbeddingProvider | None = None,
) -> SearchResponse:
    """Execute tenant-isolated dense, sparse, or parallel hybrid RRF search."""
    started = time.perf_counter()
    if document_ids is not None and len(document_ids) == 0:
        return SearchResponse(query=query, mode=mode, latency_ms=0.0, results=[])

    embedder = embedder or get_embedding_provider()

    dense_hits: list[tuple[DocumentChunk, str, float]] = []
    sparse_hits: list[tuple[DocumentChunk, str, float]] = []

    if mode == SearchMode.VECTOR:
        query_vec = await embedder.embed_query(query)
        dense_hits = await _dense_pass(workspace_id, query_vec, document_ids)
    elif mode == SearchMode.LEXICAL:
        sparse_hits = await _sparse_pass(workspace_id, query, document_ids)
    else:
        query_vec = await embedder.embed_query(query)
        # Separate sessions let asyncpg execute dense and sparse passes in parallel.
        dense_hits, sparse_hits = await asyncio.gather(
            _dense_pass(workspace_id, query_vec, document_ids),
            _sparse_pass(workspace_id, query, document_ids),
        )

    results = fuse_rrf(dense_hits, sparse_hits, top_k=top_k)
    latency_ms = round((time.perf_counter() - started) * 1000, 2)
    return SearchResponse(
        query=query,
        mode=mode,
        latency_ms=latency_ms,
        results=results,
    )

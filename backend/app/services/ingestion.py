import json
import time
import uuid
from datetime import UTC, datetime

import anyio
import redis.asyncio as aioredis
from sqlalchemy import delete

from app.core.config import get_settings
from app.core.db import AsyncSessionLocal
from app.core.logging import get_logger, log_event
from app.models.chunk import DocumentChunk
from app.models.document import Document, DocumentStatus
from app.services.chunker import chunk_blocks
from app.services.embeddings import EmbeddingProvider, get_embedding_provider
from app.services.parser import UnparseableDocumentError, parse_document_bytes
from app.services.storage import ObjectStorageService, get_storage_service

settings = get_settings()
logger = get_logger("docusearch.ingestion")

DLQ_KEY = "dlq:ingestion"


def workspace_events_channel(workspace_id: uuid.UUID | str) -> str:
    return f"workspace:{workspace_id}:document-events"


async def publish_document_event(
    redis_client: aioredis.Redis | None,
    *,
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    status: DocumentStatus,
    page_count: int | None = None,
    chunk_count: int | None = None,
    error_message: str | None = None,
) -> None:
    """Broadcast document status transitions over Redis Pub/Sub for SSE clients."""
    if redis_client is None:
        return
    payload = {
        "document_id": str(document_id),
        "workspace_id": str(workspace_id),
        "status": status.value,
        "page_count": page_count,
        "chunk_count": chunk_count,
        "error_message": error_message,
        "timestamp": datetime.now(UTC).isoformat(),
    }
    await redis_client.publish(workspace_events_channel(workspace_id), json.dumps(payload))


async def _push_dlq(
    redis_client: aioredis.Redis | None,
    *,
    document_id: uuid.UUID,
    workspace_id: uuid.UUID,
    reason: str,
) -> None:
    if redis_client is None:
        return
    entry = json.dumps(
        {
            "document_id": str(document_id),
            "workspace_id": str(workspace_id),
            "reason": reason,
            "failed_at": datetime.now(UTC).isoformat(),
        }
    )
    await redis_client.lpush(DLQ_KEY, entry)


async def _mark_failed(
    *,
    document_id: uuid.UUID,
    workspace_id: uuid.UUID,
    reason: str,
    redis_client: aioredis.Redis | None,
    send_to_dlq: bool = True,
) -> None:
    async with AsyncSessionLocal() as session:
        doc = await session.get(Document, document_id)
        if doc is not None:
            doc.status = DocumentStatus.FAILED
            doc.error_message = reason[:1000]
            await session.commit()

    if send_to_dlq:
        await _push_dlq(
            redis_client,
            document_id=document_id,
            workspace_id=workspace_id,
            reason=reason,
        )

    await publish_document_event(
        redis_client,
        workspace_id=workspace_id,
        document_id=document_id,
        status=DocumentStatus.FAILED,
        error_message=reason,
    )


async def process_document_ingestion(
    document_id: uuid.UUID,
    *,
    redis_client: aioredis.Redis | None = None,
    storage: ObjectStorageService | None = None,
    embedder: EmbeddingProvider | None = None,
    is_final_attempt: bool = True,
) -> int:
    """Run the full idempotent ingestion pipeline for a single document.

    Returns the number of chunks persisted.
    """
    storage = storage or get_storage_service()
    embedder = embedder or get_embedding_provider()
    started = time.perf_counter()

    async with AsyncSessionLocal() as session:
        doc = await session.get(Document, document_id)
        if doc is None:
            return 0
        workspace_id = doc.workspace_id
        filename = doc.filename
        mime_type = doc.mime_type
        object_key = doc.object_key

        doc.status = DocumentStatus.PARSING
        doc.error_message = None
        await session.commit()

    await publish_document_event(
        redis_client,
        workspace_id=workspace_id,
        document_id=document_id,
        status=DocumentStatus.PARSING,
    )

    try:
        raw_bytes = await storage.download_bytes(object_key)
        parsed = await anyio.to_thread.run_sync(parse_document_bytes, raw_bytes, mime_type)
        chunks = chunk_blocks(parsed.blocks, filename=filename)
        if not chunks:
            raise UnparseableDocumentError("Document produced zero indexable chunks")
    except UnparseableDocumentError as exc:
        await _mark_failed(
            document_id=document_id,
            workspace_id=workspace_id,
            reason=str(exc),
            redis_client=redis_client,
            send_to_dlq=True,
        )
        return 0
    except Exception as exc:
        if is_final_attempt:
            await _mark_failed(
                document_id=document_id,
                workspace_id=workspace_id,
                reason=f"Ingestion failed: {exc}",
                redis_client=redis_client,
                send_to_dlq=True,
            )
        raise

    async with AsyncSessionLocal() as session:
        doc = await session.get(Document, document_id)
        if doc is not None:
            doc.status = DocumentStatus.EMBEDDING
            doc.page_count = parsed.page_count
            await session.commit()

    await publish_document_event(
        redis_client,
        workspace_id=workspace_id,
        document_id=document_id,
        status=DocumentStatus.EMBEDDING,
        page_count=parsed.page_count,
    )

    try:
        vectors: list[list[float]] = []
        batch_size = max(1, settings.EMBEDDING_BATCH_SIZE)
        texts = [c.indexed_text for c in chunks]
        for start in range(0, len(texts), batch_size):
            batch_vecs = await embedder.embed_texts(texts[start : start + batch_size])
            vectors.extend(batch_vecs)

        # Atomic replacement inside one transaction guarantees idempotency on retry.
        async with AsyncSessionLocal() as session:
            await session.execute(
                delete(DocumentChunk).where(DocumentChunk.document_id == document_id)
            )
            chunk_rows = [
                DocumentChunk(
                    document_id=document_id,
                    workspace_id=workspace_id,
                    chunk_index=chunk.chunk_index,
                    raw_text=chunk.raw_text,
                    indexed_text=chunk.indexed_text,
                    section_heading=chunk.section_heading,
                    page_number=chunk.page_number,
                    bboxes=chunk.bboxes,
                    embedding=vec,
                )
                for chunk, vec in zip(chunks, vectors, strict=True)
            ]
            session.add_all(chunk_rows)

            doc = await session.get(Document, document_id)
            if doc is not None:
                doc.status = DocumentStatus.READY
                doc.page_count = parsed.page_count
                doc.error_message = None
            await session.commit()
    except Exception as exc:
        if is_final_attempt:
            await _mark_failed(
                document_id=document_id,
                workspace_id=workspace_id,
                reason=f"Embedding/persistence failed: {exc}",
                redis_client=redis_client,
                send_to_dlq=True,
            )
        raise

    await publish_document_event(
        redis_client,
        workspace_id=workspace_id,
        document_id=document_id,
        status=DocumentStatus.READY,
        page_count=parsed.page_count,
        chunk_count=len(chunks),
    )
    total_ms = round((time.perf_counter() - started) * 1000, 2)
    log_event(
        logger,
        "document_ingested",
        document_id=str(document_id),
        workspace_id=str(workspace_id),
        page_count=parsed.page_count,
        chunk_count=len(chunks),
        duration_ms=total_ms,
        ms_per_page=round(total_ms / max(1, parsed.page_count), 2),
    )
    return len(chunks)

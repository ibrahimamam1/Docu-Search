import hashlib
import json
import uuid

import httpx
import pymupdf
import pytest
import redis.asyncio as aioredis
from httpx import AsyncClient
from sqlalchemy import select

from app.core.config import get_settings
from app.core.db import AsyncSessionLocal
from app.models.chunk import DocumentChunk
from app.models.document import Document, DocumentStatus
from app.services.chunker import chunk_blocks
from app.services.embeddings import LocalHashEmbeddingProvider
from app.services.ingestion import DLQ_KEY, process_document_ingestion, workspace_events_channel
from app.services.parser import parse_document_bytes
from app.services.storage import get_storage_service

API = "/api/v1"
settings = get_settings()


def _build_sample_pdf_bytes() -> bytes:
    """Create a real 2-page PDF in memory using PyMuPDF."""
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "System Overview", fontsize=18)
    p1.insert_text(
        (72, 110),
        "FastAPI handles authentication, hybrid retrieval, and SSE streaming.",
        fontsize=11,
    )
    p2 = doc.new_page()
    p2.insert_text((72, 72), "Storage Layer", fontsize=18)
    p2.insert_text(
        (72, 110),
        "PostgreSQL with pgvector stores relational metadata, vectors, and tsvectors.",
        fontsize=11,
    )
    data = doc.tobytes()
    doc.close()
    return data


async def _register_and_get_workspace(client: AsyncClient, email: str) -> tuple[dict, str]:
    reg = await client.post(
        f"{API}/auth/register",
        json={"email": email, "password": "Password123!", "full_name": "Ingest Tester"},
    )
    assert reg.status_code == 201
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    ws_resp = await client.get(f"{API}/workspaces", headers=headers)
    return headers, ws_resp.json()[0]["id"]


def test_markdown_parser_preserves_headings_and_tables():
    md = (
        b"# Retrieval Pipeline\n\n"
        b"Hybrid search combines dense vectors and lexical matching.\n\n"
        b"| Stage | Method |\n| --- | --- |\n| Dense | HNSW Cosine |\n| Sparse | GIN tsvector |\n"
    )
    parsed = parse_document_bytes(md, "text/markdown")
    assert parsed.page_count == 1
    chunks = chunk_blocks(parsed.blocks, filename="pipeline.md", target_tokens=200)
    assert len(chunks) == 1
    assert chunks[0].section_heading == "Retrieval Pipeline"
    assert "Document: pipeline.md" in chunks[0].indexed_text
    assert "| Dense | HNSW Cosine |" in chunks[0].raw_text


@pytest.mark.asyncio
async def test_pdf_ingestion_pipeline_publishes_events_and_is_idempotent(client: AsyncClient):
    await get_storage_service().ensure_bucket_exists()
    headers, ws_id = await _register_and_get_workspace(client, "pdfuser@example.com")

    pdf_bytes = _build_sample_pdf_bytes()
    sha256 = hashlib.sha256(pdf_bytes).hexdigest()

    init_resp = await client.post(
        f"{API}/workspaces/{ws_id}/documents/upload-init",
        json={
            "filename": "architecture.pdf",
            "mime_type": "application/pdf",
            "file_size": len(pdf_bytes),
            "sha256": sha256,
        },
        headers=headers,
    )
    assert init_resp.status_code == 200
    doc_id = init_resp.json()["document"]["id"]

    async with httpx.AsyncClient() as s3:
        put_resp = await s3.put(
            init_resp.json()["upload_url"],
            content=pdf_bytes,
            headers=init_resp.json()["upload_headers"],
        )
    assert put_resp.status_code in {200, 204}

    complete_resp = await client.post(
        f"{API}/workspaces/{ws_id}/documents/{doc_id}/upload-complete",
        headers=headers,
    )
    assert complete_resp.status_code == 200
    assert complete_resp.json()["status"] == "queued"

    redis_client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    pubsub = redis_client.pubsub()
    await pubsub.subscribe(workspace_events_channel(ws_id))

    try:
        doc_uuid = uuid.UUID(doc_id)
        chunk_count = await process_document_ingestion(
            doc_uuid,
            redis_client=redis_client,
            embedder=LocalHashEmbeddingProvider(dim=384),
        )
        assert chunk_count >= 1

        # Collect published Pub/Sub status events
        statuses_seen: list[str] = []
        for _ in range(10):
            msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.2)
            if msg and isinstance(msg.get("data"), str):
                statuses_seen.append(json.loads(msg["data"])["status"])
        assert statuses_seen == ["parsing", "embedding", "ready"]

        # Verify persisted chunks, normalized bboxes, and idempotent re-run
        async with AsyncSessionLocal() as session:
            doc = await session.get(Document, doc_uuid)
            assert doc is not None
            assert doc.status == DocumentStatus.READY
            assert doc.page_count == 2

            chunks = (
                await session.execute(
                    select(DocumentChunk)
                    .where(DocumentChunk.document_id == doc.id)
                    .order_by(DocumentChunk.chunk_index)
                )
            ).scalars().all()
            assert len(chunks) == chunk_count
            assert all(len(c.bboxes) >= 1 for c in chunks)
            first_bbox = chunks[0].bboxes[0]
            assert 0.0 <= first_bbox["x"] <= 1.0
            assert 0.0 <= first_bbox["y"] <= 1.0
            assert first_bbox["page"] == 1

        # Re-running ingestion must replace chunks cleanly without duplicates
        rerun_count = await process_document_ingestion(
            doc_uuid,
            redis_client=redis_client,
            embedder=LocalHashEmbeddingProvider(dim=384),
        )
        assert rerun_count == chunk_count
        async with AsyncSessionLocal() as session:
            chunks_after = (
                await session.execute(
                    select(DocumentChunk).where(DocumentChunk.document_id == doc_uuid)
                )
            ).scalars().all()
            assert len(chunks_after) == chunk_count
    finally:
        await pubsub.unsubscribe(workspace_events_channel(ws_id))
        await pubsub.aclose()
        await redis_client.aclose()


@pytest.mark.asyncio
async def test_corrupted_pdf_routes_to_dlq_and_supports_retry(client: AsyncClient):
    await get_storage_service().ensure_bucket_exists()
    headers, ws_id = await _register_and_get_workspace(client, "badpdf@example.com")

    bad_bytes = b"%PDF-1.4\nnot a valid pdf body"
    init_resp = await client.post(
        f"{API}/workspaces/{ws_id}/documents/upload-init",
        json={
            "filename": "corrupt.pdf",
            "mime_type": "application/pdf",
            "file_size": len(bad_bytes),
            "sha256": hashlib.sha256(bad_bytes).hexdigest(),
        },
        headers=headers,
    )
    assert init_resp.status_code == 200
    doc_id = init_resp.json()["document"]["id"]

    async with httpx.AsyncClient() as s3:
        await s3.put(
            init_resp.json()["upload_url"],
            content=bad_bytes,
            headers=init_resp.json()["upload_headers"],
        )

    await client.post(
        f"{API}/workspaces/{ws_id}/documents/{doc_id}/upload-complete",
        headers=headers,
    )

    redis_client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    await redis_client.delete(DLQ_KEY)
    try:
        chunks = await process_document_ingestion(
            uuid.UUID(doc_id),
            redis_client=redis_client,
            embedder=LocalHashEmbeddingProvider(dim=384),
        )
        assert chunks == 0

        doc_resp = await client.get(
            f"{API}/workspaces/{ws_id}/documents/{doc_id}", headers=headers
        )
        assert doc_resp.status_code == 200
        assert doc_resp.json()["status"] == "failed"
        assert "Unable to open PDF" in doc_resp.json()["error_message"]

        dlq_len = await redis_client.llen(DLQ_KEY)
        assert dlq_len == 1

        # One-click retry resets status back to queued
        retry_resp = await client.post(
            f"{API}/workspaces/{ws_id}/documents/{doc_id}/retry", headers=headers
        )
        assert retry_resp.status_code == 200
        assert retry_resp.json()["status"] == "queued"
    finally:
        await redis_client.delete(DLQ_KEY)
        await redis_client.aclose()

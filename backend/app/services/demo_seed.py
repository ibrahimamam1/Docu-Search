import hashlib
import uuid

import pymupdf
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document, DocumentStatus
from app.services.ingestion import process_document_ingestion
from app.services.storage import build_object_key, get_storage_service


def _build_demo_architecture_pdf() -> bytes:
    """Create a multi-page technical PDF with clear headings for live bbox highlights."""
    doc = pymupdf.open()

    p1 = doc.new_page()
    p1.insert_text((56, 68), "DocuSearch Platform Architecture", fontsize=18)
    p1.insert_text(
        (56, 110),
        (
            "DocuSearch separates low-latency search and SSE streaming in FastAPI from\n"
            "heavy asynchronous document parsing and embedding inside an ARQ worker pool."
        ),
        fontsize=11,
    )
    p1.insert_text(
        (56, 175),
        (
            "Presigned S3 URLs keep raw binary PDF uploads off FastAPI memory. The browser\n"
            "computes SHA-256 checksums locally and uploads directly to MinIO or Cloudflare R2."
        ),
        fontsize=11,
    )

    p2 = doc.new_page()
    p2.insert_text((56, 68), "Hybrid Retrieval & Reciprocal Rank Fusion", fontsize=18)
    p2.insert_text(
        (56, 110),
        (
            "PostgreSQL with pgvector serves as the unified store for relational tenant state,\n"
            "HNSW cosine vector search (384 dimensions), and GIN tsvector lexical search."
        ),
        fontsize=11,
    )
    p2.insert_text(
        (56, 175),
        (
            "Reciprocal Rank Fusion (RRF, k=60) merges dense semantic hits and sparse lexical\n"
            "hits so exact identifiers like ERR_GATEWAY_994 and semantic paraphrases both rank high."
        ),
        fontsize=11,
    )

    p3 = doc.new_page()
    p3.insert_text((56, 68), "Security, Tenant Isolation & Rate Limiting", fontsize=18)
    p3.insert_text(
        (56, 110),
        (
            "Every workspace enforces Role-Based Access Control (Owner, Editor, Viewer) via\n"
            "FastAPI dependencies. Access tokens expire in 15 minutes; refresh tokens sit in\n"
            "HTTP-only cookies scoped to /api/v1/auth."
        ),
        fontsize=11,
    )

    data = doc.tobytes()
    doc.close()
    return data


DEMO_DOCUMENTS: list[tuple[str, str, bytes]] = [
    ("docusearch_architecture.pdf", "application/pdf", _build_demo_architecture_pdf()),
    (
        "incident_runbook.md",
        "text/markdown",
        (
            b"# Production Incident Runbook\n\n"
            b"## Error Codes\n\n"
            b"| Error Code | Component | Mitigation |\n"
            b"| --- | --- | --- |\n"
            b"| ERR_GATEWAY_994 | API Ingress | Restart ingress pod and verify TLS cert |\n"
            b"| ERR_WORKER_DLQ | Ingestion Worker | Inspect Redis `dlq:ingestion` and retry |\n"
            b"| ERR_RATE_429 | Rate Limiter | Wait for 60s sliding window reset |\n\n"
            b"## Recovery Checklist\n\n"
            b"1. Check `/health` to confirm PostgreSQL, pgvector, Redis, and Object Storage.\n"
            b"2. Inspect structured JSON logs filtered by `request_id`.\n"
        ),
    ),
    (
        "free_cloud_deployment.md",
        "text/markdown",
        (
            b"# 100% Free Cloud Deployment Stack\n\n"
            b"## Recommended Free-Tier Services\n\n"
            b"- **Frontend**: Vercel or Cloudflare Pages (free static SPA hosting).\n"
            b"- **Backend & Worker**: Render Free Web Service / Koyeb Free Tier.\n"
            b"- **PostgreSQL + pgvector**: Neon Free Tier (0.5 GB, pgvector preinstalled).\n"
            b"- **Redis**: Upstash Free Tier (serverless Redis with TLS).\n"
            b"- **Object Storage**: Cloudflare R2 (10 GB/month free, zero egress fees).\n"
            b"- **Embeddings & LLM**: Local ONNX `fastembed` (`BAAI/bge-small-en-v1.5`) + "
            b"free-tier Gemini or Groq API (or zero-key extractive mode).\n"
        ),
    ),
]


async def seed_demo_workspace(
    db: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    """Idempotently upload and index 3 sample documents into the Demo Workspace."""
    existing_count = int(
        (
            await db.execute(
                select(func.count()).select_from(Document).where(Document.workspace_id == workspace_id)
            )
        ).scalar_one()
    )
    if existing_count > 0:
        return

    storage = get_storage_service()
    await storage.ensure_bucket_exists()

    doc_ids: list[uuid.UUID] = []
    for filename, mime_type, content in DEMO_DOCUMENTS:
        doc_id = uuid.uuid4()
        object_key = build_object_key(workspace_id, doc_id, filename)
        await storage.upload_bytes(object_key, content, mime_type)

        db.add(
            Document(
                id=doc_id,
                workspace_id=workspace_id,
                uploaded_by=user_id,
                filename=filename,
                mime_type=mime_type,
                file_size=len(content),
                sha256=hashlib.sha256(content).hexdigest(),
                object_key=object_key,
                status=DocumentStatus.QUEUED,
            )
        )
        doc_ids.append(doc_id)

    await db.commit()

    for doc_id in doc_ids:
        await process_document_ingestion(doc_id)

"""Offline retrieval evaluation harness comparing Vector-Only, Lexical-Only, and Hybrid RRF.

Usage:
    cd backend
    .venv/bin/python -m eval.evaluate_retrieval
"""

import asyncio
import hashlib
import uuid
from dataclasses import dataclass

import pymupdf
from sqlalchemy import delete

from app.core.db import AsyncSessionLocal, engine
from app.models.document import Document, DocumentStatus
from app.models.workspace import Workspace
from app.schemas.search import SearchMode
from app.services.embeddings import FastEmbedProvider, get_embedding_provider
from app.services.ingestion import process_document_ingestion
from app.services.search import hybrid_search
from app.services.storage import build_object_key, get_storage_service


@dataclass(frozen=True)
class EvalQuery:
    question: str
    expected_filename: str
    expected_page: int


def _make_pdf(pages: list[tuple[str, str]]) -> bytes:
    doc = pymupdf.open()
    for heading, body in pages:
        page = doc.new_page()
        page.insert_text((56, 68), heading, fontsize=16)
        page.insert_text((56, 110), body, fontsize=11)
    data = doc.tobytes()
    doc.close()
    return data


CORPUS: list[tuple[str, bytes]] = [
    (
        "architecture_spec.pdf",
        _make_pdf(
            [
                (
                    "Control Plane vs Worker Pool",
                    ("FastAPI handles JWT authentication, RBAC checks, hybrid retrieval, and SSE.\n"
                    "Heavy PDF parsing and embedding run asynchronously inside ARQ Redis workers."),
                ),
                (
                    "Presigned Object Storage",
                    ("Browsers upload raw binary PDFs straight to MinIO or Cloudflare R2 using\n"
                    "five-minute presigned PUT URLs so large payloads never touch FastAPI RAM."),
                ),
                (
                    "SHA-256 Deduplication",
                    ("Before issuing an upload URL, FastAPI checks whether an identical SHA-256\n"
                    "checksum already exists in the workspace to avoid duplicate billing."),
                ),
            ]
        ),
    ),
    (
        "database_indexing.pdf",
        _make_pdf(
            [
                (
                    "Unified Postgres Storage",
                    ("Storing relational state, tsvector full-text indexes, and pgvector embeddings\n"
                    "in PostgreSQL eliminates dual-write synchronization bugs."),
                ),
                (
                    "HNSW Cosine Tuning",
                    ("Vector similarity uses an HNSW index with m=16, ef_construction=64, and\n"
                    "vector_cosine_ops tuned via parameter HNSW_EF_64 for sub-20ms lookup."),
                ),
                (
                    "Lexical GIN Search",
                    ("A persisted generated tsvector column indexed with GIN guarantees exact\n"
                    "recall for invoice IDs, acronyms, and proper nouns via ts_rank_cd."),
                ),
            ]
        ),
    ),
    (
        "security_auth.pdf",
        _make_pdf(
            [
                (
                    "Argon2id & Access Tokens",
                    ("User passwords are salted and hashed with Argon2id via pwdlib. Short-lived\n"
                    "HS256 JWT access tokens expire after 15 minutes."),
                ),
                (
                    "HTTP-Only Cookie Defense",
                    ("Refresh tokens reside in HTTP-only SameSite=Lax cookies scoped to /auth\n"
                    "so malicious browser scripts cannot exfiltrate long-lived credentials."),
                ),
                (
                    "Tenant Isolation RBAC",
                    ("Every workspace route checks workspace_members for Owner, Editor, or Viewer\n"
                    "rank and returns 403 Forbidden to non-members to block UUID enumeration."),
                ),
            ]
        ),
    ),
    (
        "incident_codes.pdf",
        _make_pdf(
            [
                (
                    "Gateway Outage ERR_GATEWAY_994",
                    ("Error code ERR_GATEWAY_994 indicates TLS handshake exhaustion on edge\n"
                    "ingress pods. Mitigation: rotate ingress secret and drain node pool."),
                ),
                (
                    "Billing Code INV-2026-4410",
                    ("Invoice INV-2026-4410 covers Q3 archival storage overage and carries\n"
                    "service credit SLA-99.95 for October downtime."),
                ),
                (
                    "Dead Letter Queue DLQ-INGEST-07",
                    ("Encrypted or malformed PDFs route to dlq:ingestion under alert DLQ-INGEST-07\n"
                    "and transition to FAILED with a human-readable diagnostic reason."),
                ),
            ]
        ),
    ),
    (
        "llm_grounding.pdf",
        _make_pdf(
            [
                (
                    "Context Window Budgeting",
                    ("Context assembly reserves 800 tokens for recent conversation history and\n"
                    "2400 tokens for ranked source excerpts, truncating lower-ranked hits."),
                ),
                (
                    "Inline Citation Grounding",
                    ("Prompts number every chunk [1], [2] and require the model to refuse answering\n"
                    "when retrieved passages lack supporting evidence to eliminate hallucinations."),
                ),
                (
                    "SSE Event Contract",
                    ("Streaming QA emits four explicit frame types: sources before generation,\n"
                    "token deltas, done with TTFT metrics, and error with partial output."),
                ),
            ]
        ),
    ),
]

EVAL_SET: list[EvalQuery] = [
    EvalQuery("How do we keep large file uploads out of API server memory?", "architecture_spec.pdf", 2),
    EvalQuery("Which background queue processes heavy document parsing?", "architecture_spec.pdf", 1),
    EvalQuery("How does the platform prevent re-indexing identical files?", "architecture_spec.pdf", 3),
    EvalQuery("Why store vectors and metadata in a single Postgres database?", "database_indexing.pdf", 1),
    EvalQuery("What index configuration tunes HNSW_EF_64 cosine distance?", "database_indexing.pdf", 2),
    EvalQuery("How does full-text search guarantee exact acronym matches?", "database_indexing.pdf", 3),
    EvalQuery("How are user passwords hashed before saving?", "security_auth.pdf", 1),
    EvalQuery("How does the app protect refresh tokens from XSS JavaScript theft?", "security_auth.pdf", 2),
    EvalQuery("What prevents outsiders from probing workspace UUIDs?", "security_auth.pdf", 3),
    EvalQuery("What causes ERR_GATEWAY_994 on edge ingress?", "incident_codes.pdf", 1),
    EvalQuery("Which invoice mentions service credit SLA-99.95?", "incident_codes.pdf", 2),
    EvalQuery("Look up billing details for INV-2026-4410", "incident_codes.pdf", 2),
    EvalQuery("Where do corrupted encrypted PDFs go under DLQ-INGEST-07?", "incident_codes.pdf", 3),
    EvalQuery("How many tokens are allocated for conversation turns vs source passages?", "llm_grounding.pdf", 1),
    EvalQuery("How does the assistant avoid hallucinating unsupported claims?", "llm_grounding.pdf", 2),
    EvalQuery("What are the four SSE event types streamed to the UI?", "llm_grounding.pdf", 3),
    EvalQuery("Presigned PUT upload TTL to Cloudflare R2 or MinIO", "architecture_spec.pdf", 2),
    EvalQuery("Checksums compared per workspace before upload", "architecture_spec.pdf", 3),
    EvalQuery("Avoiding dual-write sync issues between vector store and SQL", "database_indexing.pdf", 1),
    EvalQuery("GIN index and ts_rank_cd lexical scoring", "database_indexing.pdf", 3),
    EvalQuery("Fifteen minute HS256 JWT lifetime", "security_auth.pdf", 1),
    EvalQuery("Owner Editor Viewer role rank enforcement", "security_auth.pdf", 3),
    EvalQuery("SameSite Lax cookie restricted to auth path", "security_auth.pdf", 2),
    EvalQuery("Mitigation steps for TLS handshake exhaustion", "incident_codes.pdf", 1),
    EvalQuery("Time to first token TTFT reported in done frame", "llm_grounding.pdf", 3),
    EvalQuery("Truncation of lower ranked chunks within 2400 token limit", "llm_grounding.pdf", 1),
    EvalQuery("Refusing to answer when evidence is missing", "llm_grounding.pdf", 2),
    EvalQuery("Sub-20ms vector lookup m=16 ef_construction=64", "database_indexing.pdf", 2),
    EvalQuery("Async worker pool separated from FastAPI read path", "architecture_spec.pdf", 1),
    EvalQuery("Q3 archival storage overage invoice", "incident_codes.pdf", 2),
]


async def run_evaluation() -> dict[str, dict[str, float]]:
    storage = get_storage_service()
    await storage.ensure_bucket_exists()

    embedder = FastEmbedProvider(model_name="BAAI/bge-small-en-v1.5")
    ws_id = uuid.uuid4()

    async with AsyncSessionLocal() as session:
        session.add(Workspace(id=ws_id, name="Eval Benchmark Workspace"))
        await session.flush()

        doc_ids: list[uuid.UUID] = []
        object_keys: list[str] = []
        for filename, pdf_bytes in CORPUS:
            doc_id = uuid.uuid4()
            key = build_object_key(ws_id, doc_id, filename)
            object_keys.append(key)
            await storage.upload_bytes(key, pdf_bytes, "application/pdf")
            session.add(
                Document(
                    id=doc_id,
                    workspace_id=ws_id,
                    filename=filename,
                    mime_type="application/pdf",
                    file_size=len(pdf_bytes),
                    sha256=hashlib.sha256(pdf_bytes).hexdigest(),
                    object_key=key,
                    status=DocumentStatus.QUEUED,
                )
            )
            doc_ids.append(doc_id)
        await session.commit()

    try:
        for doc_id in doc_ids:
            await process_document_ingestion(doc_id, embedder=embedder)

        summary: dict[str, dict[str, float]] = {}
        for mode in (SearchMode.VECTOR, SearchMode.LEXICAL, SearchMode.HYBRID):
            hits_at_5 = 0
            rr_sum = 0.0
            latencies: list[float] = []

            for item in EVAL_SET:
                resp = await hybrid_search(
                    workspace_id=ws_id,
                    query=item.question,
                    top_k=5,
                    mode=mode,
                    embedder=embedder,
                )
                latencies.append(resp.latency_ms)

                rank_found: int | None = None
                for idx, hit in enumerate(resp.results[:5], start=1):
                    if (
                        hit.filename == item.expected_filename
                        and hit.page_number == item.expected_page
                    ):
                        rank_found = idx
                        break

                if rank_found is not None:
                    hits_at_5 += 1
                    rr_sum += 1.0 / rank_found

            total = len(EVAL_SET)
            summary[mode.value] = {
                "hit_rate_5": round((hits_at_5 / total) * 100, 1),
                "mrr_5": round(rr_sum / total, 3),
                "avg_latency_ms": round(sum(latencies) / total, 2),
            }

        print(f"\nEvaluated {len(EVAL_SET)} queries across {len(CORPUS)} multi-page PDFs:\n")
        print("| Mode | Hit Rate@5 | MRR@5 | Avg Latency (ms) |")
        print("| --- | ---: | ---: | ---: |")
        for mode_name, stats in summary.items():
            print(
                f"| {mode_name.capitalize()} | {stats['hit_rate_5']}% | "
                f"{stats['mrr_5']:.3f} | {stats['avg_latency_ms']:.2f} |"
            )
        return summary
    finally:
        for key in object_keys:
            await storage.delete_object(key)
        async with AsyncSessionLocal() as session:
            await session.execute(delete(Workspace).where(Workspace.id == ws_id))
            await session.commit()
        await engine.dispose()


if __name__ == "__main__":
    _ = get_embedding_provider  # ensure module reference stays valid
    asyncio.run(run_evaluation())

import hashlib
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from httpx import AsyncClient

from app.services.embeddings import LocalHashEmbeddingProvider
from app.services.ingestion import process_document_ingestion
from app.services.search import fuse_rrf
from app.services.storage import get_storage_service

API = "/api/v1"


def _fake_chunk(chunk_id: uuid.UUID, text: str):
    return SimpleNamespace(
        id=chunk_id,
        document_id=uuid.uuid4(),
        page_number=1,
        section_heading="Section",
        raw_text=text,
        bboxes=[],
    )


def test_rrf_fusion_boosts_chunks_present_in_both_lists():
    both_id = uuid.uuid4()
    dense_only_id = uuid.uuid4()
    sparse_only_id = uuid.uuid4()

    c_both = _fake_chunk(both_id, "Appears in both dense and sparse")
    c_dense = _fake_chunk(dense_only_id, "Dense top 1 only")
    c_sparse = _fake_chunk(sparse_only_id, "Sparse top 1 only")

    dense_hits = [(c_dense, "doc.md", 0.95), (c_both, "doc.md", 0.90)]
    sparse_hits = [(c_sparse, "doc.md", 0.80), (c_both, "doc.md", 0.70)]

    fused = fuse_rrf(dense_hits, sparse_hits, top_k=3, k=60)
    assert fused[0].chunk_id == both_id
    assert fused[0].dense_score == 0.90
    assert fused[0].sparse_score == 0.70
    assert fused[0].rrf_score > fused[1].rrf_score


async def _upload_and_ingest_markdown(
    client: AsyncClient, headers: dict, ws_id: str, filename: str, content: bytes
) -> str:
    init_resp = await client.post(
        f"{API}/workspaces/{ws_id}/documents/upload-init",
        json={
            "filename": filename,
            "mime_type": "text/markdown",
            "file_size": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
        },
        headers=headers,
    )
    assert init_resp.status_code == 200
    doc_id = init_resp.json()["document"]["id"]

    async with httpx.AsyncClient() as s3:
        put_resp = await s3.put(
            init_resp.json()["upload_url"],
            content=content,
            headers=init_resp.json()["upload_headers"],
        )
    assert put_resp.status_code in {200, 204}

    complete_resp = await client.post(
        f"{API}/workspaces/{ws_id}/documents/{doc_id}/upload-complete",
        headers=headers,
    )
    assert complete_resp.status_code == 200

    await process_document_ingestion(
        uuid.UUID(doc_id),
        embedder=LocalHashEmbeddingProvider(dim=384),
    )
    return doc_id


async def _register_and_get_workspace(client: AsyncClient, email: str) -> tuple[dict, str]:
    reg = await client.post(
        f"{API}/auth/register",
        json={"email": email, "password": "Password123!", "full_name": email.split("@")[0]},
    )
    assert reg.status_code == 201
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    ws_resp = await client.get(f"{API}/workspaces", headers=headers)
    return headers, ws_resp.json()[0]["id"]


@pytest.mark.asyncio
async def test_hybrid_search_and_strict_tenant_isolation(client: AsyncClient):
    await get_storage_service().ensure_bucket_exists()
    alice_headers, alice_ws = await _register_and_get_workspace(client, "alice.search@example.com")
    bob_headers, bob_ws = await _register_and_get_workspace(client, "bob.search@example.com")

    alice_doc1 = await _upload_and_ingest_markdown(
        client,
        alice_headers,
        alice_ws,
        "runbook.md",
        b"# Incident Runbook\n\nWhen gateway returns ERR_GATEWAY_994, restart the ingress pod.\n",
    )
    alice_doc2 = await _upload_and_ingest_markdown(
        client,
        alice_headers,
        alice_ws,
        "billing.md",
        b"# Billing Guide\n\nInvoice INV-2026-8841 covers Q4 cloud infrastructure usage.\n",
    )
    bob_doc = await _upload_and_ingest_markdown(
        client,
        bob_headers,
        bob_ws,
        "secret.md",
        b"# Secret Project\n\nSecret token ALPHA_BRAVO_SECRET belongs strictly to Bob.\n",
    )

    test_embedder = LocalHashEmbeddingProvider(dim=384)
    with patch("app.services.search.get_embedding_provider", return_value=test_embedder):
        # 1. Exact error-code match via hybrid search
        resp = await client.post(
            f"{API}/workspaces/{alice_ws}/search",
            json={"query": "ERR_GATEWAY_994", "mode": "hybrid", "top_k": 5},
            headers=alice_headers,
        )
        assert resp.status_code == 200, resp.text
        hits = resp.json()["results"]
        assert len(hits) >= 1
        assert hits[0]["document_id"] == alice_doc1
        assert "ERR_GATEWAY_994" in hits[0]["raw_text"]

        # 2. Scoped document_ids filter limits results to billing.md only
        scoped = await client.post(
            f"{API}/workspaces/{alice_ws}/search",
            json={
                "query": "INV-2026-8841",
                "document_ids": [alice_doc2],
                "mode": "hybrid",
            },
            headers=alice_headers,
        )
        assert scoped.status_code == 200
        assert len(scoped.json()["results"]) == 1
        assert scoped.json()["results"][0]["document_id"] == alice_doc2

        # 3. Tenant isolation: Alice guessing Bob's document_id inside Alice's workspace gets 0 hits
        cross_doc = await client.post(
            f"{API}/workspaces/{alice_ws}/search",
            json={
                "query": "ALPHA_BRAVO_SECRET",
                "document_ids": [bob_doc],
                "mode": "hybrid",
            },
            headers=alice_headers,
        )
        assert cross_doc.status_code == 200
        assert cross_doc.json()["results"] == []

        # 4. Alice calling Bob's workspace search endpoint directly gets 403 Forbidden
        cross_ws = await client.post(
            f"{API}/workspaces/{bob_ws}/search",
            json={"query": "ALPHA_BRAVO_SECRET"},
            headers=alice_headers,
        )
        assert cross_ws.status_code == 403

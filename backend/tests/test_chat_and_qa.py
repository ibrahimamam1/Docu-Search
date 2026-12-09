import hashlib
import json
import uuid
from collections.abc import AsyncGenerator
from unittest.mock import patch

import httpx
import pytest
from httpx import AsyncClient

from app.core.config import get_settings
from app.services.embeddings import LocalHashEmbeddingProvider
from app.services.ingestion import process_document_ingestion
from app.services.llm import LLMProvider, LLMTokenChunk
from app.services.storage import get_storage_service

API = "/api/v1"


def _parse_sse_frames(raw_body: str) -> list[tuple[str, dict]]:
    frames: list[tuple[str, dict]] = []
    for block in raw_body.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = ""
        data_raw = ""
        for line in block.splitlines():
            if line.startswith("event: "):
                event_name = line[7:].strip()
            elif line.startswith("data: "):
                data_raw = line[6:].strip()
        if event_name and data_raw:
            frames.append((event_name, json.loads(data_raw)))
    return frames


async def _setup_workspace_with_doc(client: AsyncClient, email: str) -> tuple[dict, str, str]:
    await get_storage_service().ensure_bucket_exists()
    reg = await client.post(
        f"{API}/auth/register",
        json={"email": email, "password": "Password123!", "full_name": "QA Tester"},
    )
    assert reg.status_code == 201
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    ws_id = (await client.get(f"{API}/workspaces", headers=headers)).json()[0]["id"]

    content = (
        b"# Deployment Guide\n\n"
        b"To deploy for free, use Render free web service with Neon PostgreSQL.\n"
        b"Redis sliding-window rate limits protect chat endpoints at 30 requests per minute.\n"
    )
    init_resp = await client.post(
        f"{API}/workspaces/{ws_id}/documents/upload-init",
        json={
            "filename": "deploy.md",
            "mime_type": "text/markdown",
            "file_size": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
        },
        headers=headers,
    )
    assert init_resp.status_code == 200
    doc_id = init_resp.json()["document"]["id"]

    async with httpx.AsyncClient() as s3:
        await s3.put(
            init_resp.json()["upload_url"],
            content=content,
            headers=init_resp.json()["upload_headers"],
        )

    await client.post(
        f"{API}/workspaces/{ws_id}/documents/{doc_id}/upload-complete", headers=headers
    )
    await process_document_ingestion(
        uuid.UUID(doc_id), embedder=LocalHashEmbeddingProvider(dim=384)
    )
    return headers, ws_id, doc_id


@pytest.mark.asyncio
async def test_streaming_qa_sse_contract_persistence_and_feedback(client: AsyncClient):
    headers, ws_id, doc_id = await _setup_workspace_with_doc(client, "qa@example.com")
    test_embedder = LocalHashEmbeddingProvider(dim=384)

    with patch("app.services.search.get_embedding_provider", return_value=test_embedder):
        stream_resp = await client.post(
            f"{API}/workspaces/{ws_id}/chat/stream",
            json={"query": "How do I deploy for free?", "document_ids": [doc_id]},
            headers=headers,
        )

    assert stream_resp.status_code == 200
    assert stream_resp.headers["content-type"].startswith("text/event-stream")

    frames = _parse_sse_frames(stream_resp.text)
    events = [name for name, _ in frames]
    assert events[0] == "sources"
    assert "token" in events
    assert events[-1] == "done"

    sources_data = frames[0][1]
    session_id = sources_data["session_id"]
    assert len(sources_data["citations"]) >= 1
    assert sources_data["citations"][0]["document_id"] == doc_id
    assert sources_data["citations"][0]["citation_index"] == 1

    streamed_text = "".join(data["delta"] for name, data in frames if name == "token")
    assert "[1]" in streamed_text
    assert "Neon" in streamed_text or "Render" in streamed_text

    done_data = frames[-1][1]
    message_id = done_data["message_id"]
    assert done_data["latency_ms"] >= 0
    assert done_data["completion_tokens"] > 0

    # Verify session and persisted messages + citations
    sessions = (await client.get(f"{API}/workspaces/{ws_id}/chat/sessions", headers=headers)).json()
    assert len(sessions) == 1
    assert sessions[0]["id"] == session_id

    msgs = (
        await client.get(
            f"{API}/workspaces/{ws_id}/chat/sessions/{session_id}/messages",
            headers=headers,
        )
    ).json()
    assert len(msgs) == 2
    assert msgs[0]["role"] == "user"
    assert msgs[1]["role"] == "assistant"
    assert len(msgs[1]["citations"]) >= 1

    # Submit thumbs-up + citation accuracy feedback
    fb_resp = await client.post(
        f"{API}/workspaces/{ws_id}/chat/messages/{message_id}/feedback",
        json={"feedback": 1, "citation_accurate": True},
        headers=headers,
    )
    assert fb_resp.status_code == 200
    assert fb_resp.json()["feedback"] == 1
    assert fb_resp.json()["citation_accurate"] is True


@pytest.mark.asyncio
async def test_streaming_qa_handles_midstream_llm_error_gracefully(client: AsyncClient):
    headers, ws_id, doc_id = await _setup_workspace_with_doc(client, "llmerr@example.com")
    test_embedder = LocalHashEmbeddingProvider(dim=384)

    class BrokenLLM(LLMProvider):
        async def stream_chat(
            self, *, system_prompt: str, messages: list[dict[str, str]], max_tokens: int = 700
        ) -> AsyncGenerator[LLMTokenChunk, None]:
            yield LLMTokenChunk(delta="Partial answer ")
            raise RuntimeError("upstream 503")

    with (
        patch("app.services.search.get_embedding_provider", return_value=test_embedder),
        patch("app.api.routes.chat.get_llm_provider", return_value=BrokenLLM()),
    ):
        resp = await client.post(
            f"{API}/workspaces/{ws_id}/chat/stream",
            json={"query": "Deploy?", "document_ids": [doc_id]},
            headers=headers,
        )

    assert resp.status_code == 200
    frames = _parse_sse_frames(resp.text)
    assert frames[0][0] == "sources"
    assert frames[1] == ("token", {"delta": "Partial answer "})
    assert frames[-1][0] == "error"
    assert frames[-1][1]["partial_content"] == "Partial answer "


@pytest.mark.asyncio
async def test_chat_rate_limit_enforces_429(client: AsyncClient):
    headers, ws_id, _ = await _setup_workspace_with_doc(client, "ratelimit@example.com")
    test_embedder = LocalHashEmbeddingProvider(dim=384)
    settings = get_settings()

    with (
        patch("app.services.search.get_embedding_provider", return_value=test_embedder),
        patch.object(settings, "RATE_LIMIT_CHAT_PER_MIN", 2),
    ):
        r1 = await client.post(
            f"{API}/workspaces/{ws_id}/chat/stream",
            json={"query": "First", "document_ids": []},
            headers=headers,
        )
        r2 = await client.post(
            f"{API}/workspaces/{ws_id}/chat/stream",
            json={"query": "Second", "document_ids": []},
            headers=headers,
        )
        r3 = await client.post(
            f"{API}/workspaces/{ws_id}/chat/stream",
            json={"query": "Third", "document_ids": []},
            headers=headers,
        )
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429
    assert "Retry-After" in r3.headers

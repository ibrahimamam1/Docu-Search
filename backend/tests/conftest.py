import os

# Use fast deterministic embeddings in Pytest so tests never download models over network.
os.environ["EMBEDDING_PROVIDER"] = "local-hash"

from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock, patch

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.core.db import AsyncSessionLocal, engine
from app.main import app


@pytest_asyncio.fixture(autouse=True)
async def clean_db() -> AsyncGenerator[None, None]:
    """Reset relational tables before each test against real PostgreSQL."""
    async with AsyncSessionLocal() as session:
        await session.execute(
            text(
                "TRUNCATE TABLE message_citations, chat_messages, chat_sessions, "
                "document_chunks, documents, workspace_members, workspaces, users CASCADE"
            )
        )
        await session.commit()
    await engine.dispose()
    yield
    # Dispose pooled asyncpg connections so the next test's event loop starts fresh.
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
def prevent_live_worker_race():
    """Avoid pushing test jobs onto a developer's concurrently running ARQ worker."""
    with patch("arq.connections.ArqRedis.enqueue_job", new_callable=AsyncMock):
        yield


@pytest_asyncio.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    """Async HTTP client wired directly to the FastAPI ASGI app."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac

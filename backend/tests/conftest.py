from collections.abc import AsyncGenerator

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


@pytest_asyncio.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    """Async HTTP client wired directly to the FastAPI ASGI app."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac

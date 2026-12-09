import uuid
from typing import Any, ClassVar

import redis.asyncio as aioredis
from arq import Retry
from arq.connections import RedisSettings

from app.core.config import get_settings
from app.core.db import engine
from app.services.embeddings import get_embedding_provider
from app.services.ingestion import process_document_ingestion
from app.services.parser import UnparseableDocumentError

settings = get_settings()
MAX_TRIES = 3


async def startup(ctx: dict[str, Any]) -> None:
    """Initialize shared Redis Pub/Sub client and warm up embedding model on worker boot."""
    ctx["redis"] = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    ctx["embedder"] = get_embedding_provider()


async def shutdown(ctx: dict[str, Any]) -> None:
    """Gracefully close worker connections."""
    redis_client: aioredis.Redis | None = ctx.get("redis")
    if redis_client is not None:
        await redis_client.aclose()
    await engine.dispose()


async def ingest_document_job(ctx: dict[str, Any], document_id_str: str) -> int:
    """ARQ task executing document extraction, chunking, embedding, and atomic DB write."""
    document_id = uuid.UUID(document_id_str)
    job_try = int(ctx.get("job_try", 1))
    is_final_attempt = job_try >= MAX_TRIES

    try:
        return await process_document_ingestion(
            document_id,
            redis_client=ctx.get("redis"),
            embedder=ctx.get("embedder"),
            is_final_attempt=is_final_attempt,
        )
    except UnparseableDocumentError:
        return 0
    except Exception as exc:
        if not is_final_attempt:
            # Bounded exponential backoff: 5s, 20s
            raise Retry(defer=5 * (4 ** (job_try - 1))) from exc
        raise


class WorkerSettings:
    """ARQ worker configuration (`arq app.worker.WorkerSettings`)."""

    functions: ClassVar = [ingest_document_job]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(settings.REDIS_URL)
    max_tries = MAX_TRIES
    job_timeout = 300

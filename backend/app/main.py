import time
import uuid
from contextlib import asynccontextmanager
from typing import Any

import httpx
import redis.asyncio as aioredis
from arq import create_pool
from arq.connections import RedisSettings
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api.router import api_router
from app.core.config import get_settings
from app.core.db import AsyncSessionLocal, engine
from app.core.logging import configure_logging, get_logger, log_event, request_id_ctx
from app.services.storage import get_storage_service

settings = get_settings()
configure_logging()
logger = get_logger("docusearch.api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage startup and shutdown of shared async clients."""
    app.state.redis = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    app.state.arq = await create_pool(RedisSettings.from_dsn(settings.REDIS_URL))
    app.state.http = httpx.AsyncClient(timeout=3.0)
    await get_storage_service().ensure_bucket_exists()
    try:
        yield
    finally:
        await app.state.http.aclose()
        await app.state.arq.aclose()
        await app.state.redis.aclose()
        app.state.http = None
        app.state.arq = None
        app.state.redis = None
        await engine.dispose()


app = FastAPI(
    title=settings.APP_NAME,
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.FRONTEND_ORIGIN],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    """Attach/propagate X-Request-ID and emit structured request timing logs."""
    req_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
    token = request_id_ctx.set(req_id)
    started = time.perf_counter()
    try:
        response = await call_next(request)
    finally:
        request_id_ctx.reset(token)

    duration_ms = round((time.perf_counter() - started) * 1000, 2)
    response.headers["X-Request-ID"] = req_id
    log_event(
        logger,
        "http_request",
        method=request.method,
        path=request.url.path,
        status_code=response.status_code,
        duration_ms=duration_ms,
    )
    return response


app.include_router(api_router, prefix=settings.API_V1_PREFIX)


async def _check_postgres() -> dict[str, Any]:
    try:
        async with AsyncSessionLocal() as session:
            await session.execute(text("SELECT 1"))
            res = await session.execute(
                text("SELECT extname FROM pg_extension WHERE extname = 'vector'")
            )
            has_pgvector = res.scalar_one_or_none() == "vector"
        return {"ok": True, "pgvector_enabled": has_pgvector}
    except (SQLAlchemyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}


async def _check_redis(redis_client: aioredis.Redis) -> dict[str, Any]:
    try:
        pong = await redis_client.ping()
        return {"ok": bool(pong)}
    except (RedisError, OSError) as exc:
        return {"ok": False, "error": str(exc)}


async def _check_object_storage(http_client: httpx.AsyncClient) -> dict[str, Any]:
    try:
        resp = await http_client.get(f"{settings.S3_ENDPOINT_URL}/minio/health/live")
        return {"ok": resp.status_code == 200, "status_code": resp.status_code}
    except (httpx.HTTPError, OSError) as exc:
        return {"ok": False, "error": str(exc)}


@app.get("/health", tags=["system"])
async def health_check() -> JSONResponse:
    """Verify FastAPI can reach PostgreSQL (pgvector), Redis, and MinIO."""
    pg = await _check_postgres()
    rd = await _check_redis(app.state.redis)
    s3 = await _check_object_storage(app.state.http)

    all_ok = pg["ok"] and rd["ok"] and s3["ok"]
    http_status = status.HTTP_200_OK if all_ok else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(
        status_code=http_status,
        content={
            "status": "healthy" if all_ok else "degraded",
            "environment": settings.ENVIRONMENT,
            "services": {
                "postgres": pg,
                "redis": rd,
                "object_storage": s3,
            },
        },
    )

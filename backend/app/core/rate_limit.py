import time
import uuid

import redis.asyncio as aioredis
from fastapi import HTTPException, Request, status

from app.core.config import get_settings

settings = get_settings()


async def enforce_sliding_window_rate_limit(
    *,
    request: Request,
    bucket: str,
    subject_id: uuid.UUID | str,
    limit: int,
    window_seconds: int = 60,
) -> None:
    """Enforce a Redis sorted-set sliding-window rate limit."""
    redis_client: aioredis.Redis | None = getattr(request.app.state, "redis", None)
    created_temp = False
    if redis_client is None:
        redis_client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
        created_temp = True

    now_ms = int(time.time() * 1000)
    window_start_ms = now_ms - (window_seconds * 1000)
    key = f"rl:{bucket}:{subject_id}"
    member = f"{now_ms}:{uuid.uuid4().hex[:8]}"

    try:
        pipe = redis_client.pipeline(transaction=True)
        pipe.zremrangebyscore(key, 0, window_start_ms)
        pipe.zcard(key)
        pipe.zadd(key, {member: now_ms})
        pipe.expire(key, window_seconds + 5)
        _, current_count, _, _ = await pipe.execute()

        if int(current_count) >= limit:
            await redis_client.zrem(key, member)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded ({limit} requests per {window_seconds}s)",
                headers={"Retry-After": str(window_seconds)},
            )
    finally:
        if created_temp:
            await redis_client.aclose()

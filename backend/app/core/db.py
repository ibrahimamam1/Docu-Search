from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import get_settings

settings = get_settings()

# PgBouncer transaction poolers (e.g. Neon `-pooler`) require disabling asyncpg statement cache.
_connect_args: dict[str, int] = {}
if "-pooler." in settings.DATABASE_URL:
    _connect_args["statement_cache_size"] = 0

# Async engine using asyncpg. pool_pre_ping avoids stale connections after DB restarts.
engine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.DEBUG,
    pool_pre_ping=True,
    connect_args=_connect_args,
)

# expire_on_commit=False keeps ORM attributes readable after await session.commit()
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    """Shared SQLAlchemy declarative base for all ORM models."""


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency yielding one async database session per request."""
    async with AsyncSessionLocal() as session:
        yield session

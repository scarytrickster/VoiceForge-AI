import ssl

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings


def create_database_engine() -> AsyncEngine:
    """Build a PostgreSQL engine with certificate and hostname verification."""
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is required for database access.")

    url = make_url(settings.database_url.get_secret_value())
    if url.drivername not in {"postgres", "postgresql", "postgresql+asyncpg"}:
        raise ValueError("Expected a PostgreSQL URL.")

    # SQLAlchemy passes query options as keywords. asyncpg accepts ssl,
    # but cannot enforce libpq's separate channel_binding requirement.
    url = url.set(drivername="postgresql+asyncpg").difference_update_query(
        ["sslmode", "channel_binding", "ssl"]
    )
    return create_async_engine(
        url,
        connect_args={"ssl": ssl.create_default_context()},
        pool_size=settings.pool_size,
        max_overflow=settings.max_overflow,
        pool_timeout=settings.pool_timeout,
        pool_pre_ping=settings.pool_pre_ping,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create independent sessions backed by the supplied engine's pool."""
    return async_sessionmaker(bind=engine, expire_on_commit=False)

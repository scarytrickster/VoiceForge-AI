import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.agents import router as agents_router
from app.api.chat import router as chat_router
from app.api.conversations import router as conversations_router
from app.api.dependencies import require_loopback
from app.api.messages import router as messages_router
from app.api.playground import router as playground_router
from app.api.reservations import router as reservations_router
from app.core.config import settings
from app.db.database import create_database_engine, create_session_factory
from app.db.dependencies import get_db

READINESS_TIMEOUT_SECONDS = 5.0


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    engine = None
    app.state.session_factory = None
    try:
        if settings.database_url:
            try:
                engine = create_database_engine()
                app.state.session_factory = create_session_factory(engine)
            except Exception:
                logging.getLogger(__name__).error("Database initialization failed.")
        yield
    finally:
        app.state.session_factory = None
        if engine is not None:
            await engine.dispose()


app = FastAPI(
    lifespan=lifespan,
    title=settings.app_name,
    version=settings.app_version,
    debug=settings.debug,
)

if settings.environment == "development":
    app.include_router(playground_router, dependencies=[Depends(require_loopback)])
    local_api = APIRouter(prefix="/api/v1", dependencies=[Depends(require_loopback)])
    local_api.include_router(agents_router)
    local_api.include_router(conversations_router)
    local_api.include_router(messages_router)
    local_api.include_router(chat_router)
    local_api.include_router(reservations_router)
    app.include_router(local_api)


@app.get("/health")
async def health_check() -> dict[str, str]:
    return {
        "status": "healthy",
        "service": settings.service_name,
        "version": app.version,
    }


@app.get("/ready", responses={503: {"description": "Database unavailable"}})
async def readiness_check(
    session: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> dict[str, str]:
    try:
        # The first statement also checks out a pooled connection.
        async with asyncio.timeout(READINESS_TIMEOUT_SECONDS):
            result = await session.scalar(text("SELECT 1"))
    except Exception:
        raise HTTPException(status_code=503, detail="Database unavailable") from None
    if result != 1:
        raise HTTPException(status_code=503, detail="Database unavailable")
    return {"status": "ready"}

from collections.abc import AsyncIterator

from fastapi import HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    """Give the request its own session. Services decide when to commit."""
    factory = getattr(request.app.state, "session_factory", None)
    if factory is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    # Translate setup and cleanup failures without hiding endpoint exceptions.
    in_endpoint = False
    try:
        async with factory() as session:
            in_endpoint = True
            yield session
            in_endpoint = False
    except Exception:
        if in_endpoint:
            raise
        raise HTTPException(status_code=503, detail="Database unavailable") from None

from ipaddress import ip_address
from typing import Annotated

from fastapi import Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.dependencies import get_db

Database = Annotated[AsyncSession, Depends(get_db, scope="function")]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=2**63 - 1)]


async def require_loopback(request: Request) -> None:
    try:
        if request.client and ip_address(request.client.host).is_loopback:
            return
    except ValueError:
        pass
    raise HTTPException(status_code=403, detail="Local access only")

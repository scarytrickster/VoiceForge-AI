from collections.abc import Sequence
from ipaddress import ip_address
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.dependencies import get_db
from app.db.models import Agent
from app.schemas.agents import AgentCreate, AgentResponse, AgentUpdate
from app.services import agents


async def require_loopback(request: Request) -> None:
    try:
        if request.client and ip_address(request.client.host).is_loopback:
            return
    except ValueError:
        pass
    raise HTTPException(status_code=403, detail="Local access only")


router = APIRouter(prefix="/agents", tags=["Agents"], dependencies=[Depends(require_loopback)])
Database = Annotated[AsyncSession, Depends(get_db, scope="function")]


@router.post("", response_model=AgentResponse, status_code=status.HTTP_201_CREATED)
async def create_agent(data: AgentCreate, db: Database) -> Agent:
    return await agents.create_agent(db, data)


@router.get("", response_model=list[AgentResponse])
async def list_agents(
    db: Database,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
) -> Sequence[Agent]:
    return await agents.list_agents(db, limit, offset)


@router.get("/{agent_id}", response_model=AgentResponse)
async def get_agent(agent_id: UUID, db: Database) -> Agent:
    agent = await agents.get_agent(db, agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent


@router.patch("/{agent_id}", response_model=AgentResponse)
async def update_agent(agent_id: UUID, data: AgentUpdate, db: Database) -> Agent:
    agent = await agents.update_agent(db, agent_id, data)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent

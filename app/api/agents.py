from collections.abc import Sequence
from uuid import UUID

from fastapi import APIRouter, HTTPException, status

from app.api.dependencies import Database, Limit, Offset
from app.db.models import Agent
from app.schemas.agents import AgentCreate, AgentResponse, AgentUpdate
from app.services import agents


router = APIRouter(prefix="/agents", tags=["Agents"])


@router.post("", response_model=AgentResponse, status_code=status.HTTP_201_CREATED)
async def create_agent(data: AgentCreate, db: Database) -> Agent:
    return await agents.create_agent(db, data)


@router.get("", response_model=list[AgentResponse])
async def list_agents(
    db: Database,
    limit: Limit = 20,
    offset: Offset = 0,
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

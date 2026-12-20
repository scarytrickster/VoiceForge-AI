from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Agent
from app.schemas.agents import AgentCreate, AgentUpdate


async def create_agent(db: AsyncSession, data: AgentCreate) -> Agent:
    agent = Agent(**data.model_dump())
    db.add(agent)
    await db.commit()
    await db.refresh(agent)
    return agent


async def list_agents(db: AsyncSession, limit: int, offset: int) -> Sequence[Agent]:
    query = (
        select(Agent)
        .order_by(Agent.created_at.desc(), Agent.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return (await db.scalars(query)).all()


async def get_agent(db: AsyncSession, agent_id: UUID) -> Agent | None:
    return await db.get(Agent, agent_id)


async def update_agent(db: AsyncSession, agent_id: UUID, data: AgentUpdate) -> Agent | None:
    agent = await get_agent(db, agent_id)
    if agent is None:
        return None
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(agent, field, value)
    await db.commit()
    await db.refresh(agent)
    return agent

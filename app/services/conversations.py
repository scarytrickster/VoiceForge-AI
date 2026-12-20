from collections.abc import Sequence
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Agent, Conversation
from app.schemas.conversations import ConversationCreate


async def create_conversation(db: AsyncSession, data: ConversationCreate) -> Conversation:
    async with db.begin():
        # FOR SHARE allows other creates but prevents concurrent deactivation.
        agent = await db.get(Agent, data.agent_id, with_for_update={"read": True})
        if agent is None:
            raise HTTPException(404, "Agent not found")
        if not agent.is_active:
            raise HTTPException(409, "Agent is inactive")
        conversation = Conversation(agent_id=agent.id, channel=data.channel)
        db.add(conversation)
    return conversation


async def list_conversations(
    db: AsyncSession, agent_id: UUID | None, limit: int, offset: int
) -> Sequence[Conversation]:
    query = select(Conversation)
    if agent_id is not None:
        query = query.where(Conversation.agent_id == agent_id)
    query = query.order_by(Conversation.created_at.desc(), Conversation.id.desc())
    return (await db.scalars(query.limit(limit).offset(offset))).all()


async def get_conversation(
    db: AsyncSession, conversation_id: UUID, *, lock: bool = False
) -> Conversation:
    conversation = await db.get(
        Conversation, conversation_id, with_for_update=lock, populate_existing=lock
    )
    if conversation is None:
        raise HTTPException(404, "Conversation not found")
    return conversation


async def close_conversation(db: AsyncSession, conversation_id: UUID) -> Conversation:
    async with db.begin():
        conversation = await get_conversation(db, conversation_id, lock=True)
        if conversation.status == "open":
            conversation.status = "closed"
            await db.flush()
            await db.refresh(conversation, ["updated_at"])
    return conversation

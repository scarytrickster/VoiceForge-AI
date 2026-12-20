from collections.abc import Sequence
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Conversation, Message
from app.schemas.messages import MessageCreate
from app.services.conversations import get_conversation


async def lock_open_conversation(db: AsyncSession, conversation_id: UUID) -> Conversation:
    conversation = await get_conversation(db, conversation_id, lock=True)
    if conversation.status != "open":
        raise HTTPException(409, "Conversation is closed")
    return conversation


def add_message(
    db: AsyncSession, conversation_id: UUID, role: Literal["user", "assistant"], content: str
) -> Message:
    """Stage a row inside the caller's locked conversation transaction."""
    message = Message(
        conversation_id=conversation_id, role=role, content=content,
        created_at=func.statement_timestamp(),
    )
    db.add(message)
    return message


async def append_message(db: AsyncSession, conversation_id: UUID, data: MessageCreate) -> Message:
    async with db.begin():
        await lock_open_conversation(db, conversation_id)
        return add_message(db, conversation_id, "user", data.content)


async def list_messages(
    db: AsyncSession, conversation_id: UUID, limit: int, offset: int
) -> Sequence[Message]:
    await get_conversation(db, conversation_id)
    query = (
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at, Message.id)
        .limit(limit)
        .offset(offset)
    )
    return (await db.scalars(query)).all()

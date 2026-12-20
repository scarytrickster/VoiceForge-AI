from collections.abc import Sequence
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Message
from app.schemas.messages import MessageCreate
from app.services.conversations import get_conversation


async def append_message(db: AsyncSession, conversation_id: UUID, data: MessageCreate) -> Message:
    async with db.begin():
        conversation = await get_conversation(db, conversation_id, lock=True)
        if conversation.status != "open":
            raise HTTPException(409, "Conversation is closed")
        message = Message(
            conversation_id=conversation_id,
            role="user",
            content=data.content,
            # Use the INSERT time after any lock wait, not the transaction start.
            created_at=func.statement_timestamp(),
        )
        db.add(message)
    return message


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

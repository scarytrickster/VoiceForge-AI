from collections.abc import Sequence
from uuid import UUID

from fastapi import APIRouter, status

from app.api.dependencies import Database, Limit, Offset
from app.db.models import Message
from app.schemas.messages import MessageCreate, MessageResponse
from app.services import messages

router = APIRouter(prefix="/conversations/{conversation_id}/messages", tags=["Messages"])


@router.post("", response_model=MessageResponse, status_code=status.HTTP_201_CREATED)
async def append_message(conversation_id: UUID, data: MessageCreate, db: Database) -> Message:
    return await messages.append_message(db, conversation_id, data)


@router.get("", response_model=list[MessageResponse])
async def list_messages(
    conversation_id: UUID, db: Database, limit: Limit = 20, offset: Offset = 0
) -> Sequence[Message]:
    return await messages.list_messages(db, conversation_id, limit, offset)

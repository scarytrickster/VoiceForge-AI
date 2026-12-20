from collections.abc import Sequence
from uuid import UUID

from fastapi import APIRouter, status

from app.api.dependencies import Database, Limit, Offset
from app.db.models import Conversation
from app.schemas.conversations import ConversationCreate, ConversationResponse
from app.services import conversations

router = APIRouter(prefix="/conversations", tags=["Conversations"])


@router.post("", response_model=ConversationResponse, status_code=status.HTTP_201_CREATED)
async def create_conversation(data: ConversationCreate, db: Database) -> Conversation:
    return await conversations.create_conversation(db, data)


@router.get("", response_model=list[ConversationResponse])
async def list_conversations(
    db: Database, agent_id: UUID | None = None, limit: Limit = 20, offset: Offset = 0
) -> Sequence[Conversation]:
    return await conversations.list_conversations(db, agent_id, limit, offset)


@router.get("/{conversation_id}", response_model=ConversationResponse)
async def get_conversation(conversation_id: UUID, db: Database) -> Conversation:
    return await conversations.get_conversation(db, conversation_id)


@router.post("/{conversation_id}/close", response_model=ConversationResponse)
async def close_conversation(conversation_id: UUID, db: Database) -> Conversation:
    return await conversations.close_conversation(db, conversation_id)

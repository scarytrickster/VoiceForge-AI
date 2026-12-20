from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from app.api.dependencies import Database
from app.llm.groq import GroqProvider
from app.llm.provider import LLMProvider
from app.schemas.chat import ChatResponse
from app.schemas.messages import MessageCreate
from app.services.chat import chat

router = APIRouter(prefix="/conversations", tags=["Chat"])


def get_provider() -> LLMProvider:
    return GroqProvider()


@router.post("/{conversation_id}/chat")
async def send_chat(
    conversation_id: UUID,
    data: MessageCreate,
    db: Database,
    provider: Annotated[LLMProvider, Depends(get_provider)],
) -> ChatResponse:
    return await chat(db, conversation_id, data, provider)

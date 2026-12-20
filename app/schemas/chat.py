from pydantic import BaseModel

from app.llm.provider import TokenUsage
from app.schemas.messages import MessageResponse


class ChatResponse(BaseModel):
    message: MessageResponse
    usage: TokenUsage | None = None

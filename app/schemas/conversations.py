from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

Channel = Literal["chat", "web_voice", "phone_call"]


class ConversationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: UUID
    channel: Channel


class ConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    agent_id: UUID
    channel: Channel
    status: Literal["open", "closed"]
    created_at: datetime
    updated_at: datetime

from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StrictBool, StringConstraints, model_validator

AgentName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
SystemPrompt = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class AgentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: AgentName
    system_prompt: SystemPrompt
    is_active: StrictBool = True


class AgentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: AgentName | None = None
    system_prompt: SystemPrompt | None = None
    is_active: StrictBool | None = None

    @model_validator(mode="after")
    def validate_changes(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update")
        if any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("Agent fields cannot be null")
        return self


class AgentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    system_prompt: str
    is_active: bool
    created_at: datetime
    updated_at: datetime

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, computed_field, field_validator

from app.core.restaurant import SLOT


class RestaurantTableResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    label: str
    capacity: int


class SlotRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    party_size: int = Field(strict=True, ge=1, le=8)
    starts_at: AwareDatetime = Field(description="Future ISO 8601 start with UTC offset")

    @field_validator("starts_at", mode="before")
    @classmethod
    def require_timestamp(cls, value: object) -> datetime:
        if isinstance(value, datetime):
            return value
        if isinstance(value, str):
            return datetime.fromisoformat(value)
        raise ValueError("Provide an ISO 8601 timestamp with an offset")

    @field_validator("starts_at")
    @classmethod
    def as_utc(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)


class AvailabilityResponse(SlotRequest):
    available: bool
    ends_at: AwareDatetime


class ReservationAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: StrictBool

    @field_validator("confirm")
    @classmethod
    def require_confirmation(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Explicit confirmation is required")
        return value


class ReservationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    conversation_id: UUID
    table_id: UUID | None
    status: Literal["pending", "confirmed", "cancelled"]
    party_size: int
    starts_at: AwareDatetime
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @computed_field
    @property
    def ends_at(self) -> datetime:
        return self.starts_at + SLOT

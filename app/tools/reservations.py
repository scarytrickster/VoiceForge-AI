from dataclasses import dataclass
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.restaurant import LOCAL_ZONE, schedule_for
from app.schemas.reservations import SlotRequest
from app.services import reservations


@dataclass(frozen=True)
class ToolContext:
    """Trusted request information, never part of the model's JSON schema."""
    db: AsyncSession
    conversation_id: UUID


class ReservationLookup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reservation_id: UUID


async def check_availability(context: ToolContext, inputs: SlotRequest) -> dict:
    result = await reservations.check_availability(context.db, context.conversation_id, inputs)
    return {**result.model_dump(mode="json"), **schedule_for(result.starts_at.astimezone(LOCAL_ZONE).date())}


async def prepare_reservation(context: ToolContext, inputs: SlotRequest) -> dict:
    result = await reservations.prepare_reservation(context.db, context.conversation_id, inputs)
    return result.model_dump(mode="json", exclude={"conversation_id", "table_id"})


async def get_reservation(context: ToolContext, inputs: ReservationLookup) -> dict:
    result = await reservations.get_reservation(
        context.db, context.conversation_id, inputs.reservation_id
    )
    return result.model_dump(mode="json", exclude={"conversation_id", "table_id"})

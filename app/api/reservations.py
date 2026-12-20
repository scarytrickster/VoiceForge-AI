from uuid import UUID

from fastapi import APIRouter

from app.api.dependencies import Database, Limit, Offset
from app.schemas.reservations import (
    AvailabilityResponse,
    ReservationAction,
    ReservationResponse,
    SlotRequest,
)
from app.services import reservations

router = APIRouter(
    prefix="/conversations/{conversation_id}/reservations", tags=["Reservations"]
)


@router.post("/availability")
async def availability(
    conversation_id: UUID, data: SlotRequest, db: Database
) -> AvailabilityResponse:
    return await reservations.check_availability(db, conversation_id, data)


@router.post("")
async def prepare(conversation_id: UUID, data: SlotRequest, db: Database) -> ReservationResponse:
    return await reservations.prepare_reservation(db, conversation_id, data)


@router.get("")
async def history(
    conversation_id: UUID, db: Database, limit: Limit = 20, offset: Offset = 0
) -> list[ReservationResponse]:
    return await reservations.list_reservations(db, conversation_id, limit, offset)


@router.get("/{reservation_id}")
async def retrieve(conversation_id: UUID, reservation_id: UUID, db: Database) -> ReservationResponse:
    return await reservations.get_reservation(db, conversation_id, reservation_id)


@router.post("/{reservation_id}/confirm")
async def confirm(
    conversation_id: UUID, reservation_id: UUID, action: ReservationAction, db: Database
) -> ReservationResponse:
    return await reservations.confirm_reservation(db, conversation_id, reservation_id)


@router.post("/{reservation_id}/cancel")
async def cancel(
    conversation_id: UUID, reservation_id: UUID, action: ReservationAction, db: Database
) -> ReservationResponse:
    return await reservations.cancel_reservation(db, conversation_id, reservation_id)

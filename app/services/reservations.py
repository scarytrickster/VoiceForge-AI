from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.restaurant import SLOT, validate_slot
from app.db.models import Agent, Conversation, Reservation, RestaurantTable
from app.schemas.reservations import AvailabilityResponse, ReservationResponse, SlotRequest


async def _scope(db: AsyncSession, conversation_id: UUID, *, lock: bool = False) -> bool:
    """Require TableTalk ownership. Return whether new bookings are allowed."""
    query = (
        select(Conversation.status, Agent.is_active)
        .join(Agent, Conversation.agent_id == Agent.id)
        .where(Conversation.id == conversation_id, Agent.id == settings.tabletalk_agent_id)
    )
    if lock:
        query = query.with_for_update(of=Conversation)
    row = (await db.execute(query)).one_or_none()
    if row is None:
        raise HTTPException(404, "TableTalk conversation not found")
    return row.status == "open" and row.is_active


def _validate(starts_at: datetime) -> None:
    try:
        validate_slot(starts_at, datetime.now(UTC))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


async def _free_table(db: AsyncSession, party_size: int, starts_at: datetime) -> UUID | None:
    taken = select(Reservation.id).where(
        Reservation.table_id == RestaurantTable.id,
        Reservation.starts_at == starts_at,
        Reservation.status == "confirmed",
    ).exists()
    return await db.scalar(
        select(RestaurantTable.id)
        .where(RestaurantTable.capacity >= party_size, ~taken)
        .order_by(RestaurantTable.capacity, RestaurantTable.id)
        .limit(1)
    )


async def check_availability(
    db: AsyncSession, conversation_id: UUID, data: SlotRequest
) -> AvailabilityResponse:
    async with db.begin():
        await _scope(db, conversation_id)
        _validate(data.starts_at)
        table_id = await _free_table(db, data.party_size, data.starts_at)
        return AvailabilityResponse(
            **data.model_dump(), ends_at=data.starts_at + SLOT, available=table_id is not None
        )


async def prepare_reservation(
    db: AsyncSession, conversation_id: UUID, data: SlotRequest
) -> ReservationResponse:
    async with db.begin():
        if not await _scope(db, conversation_id, lock=True):
            raise HTTPException(409, "Conversation closed or agent inactive")
        _validate(data.starts_at)
        existing = await db.scalar(select(Reservation).where(
            Reservation.conversation_id == conversation_id,
            Reservation.starts_at == data.starts_at,
            Reservation.status != "cancelled",
        ))
        if existing:
            if existing.party_size != data.party_size:
                raise HTTPException(409, "A different party already has this conversation slot")
            return ReservationResponse.model_validate(existing)
        if await _free_table(db, data.party_size, data.starts_at) is None:
            raise HTTPException(409, "No suitable table available")

        # A model may create a proposal, but only a human action can claim inventory.
        reservation = Reservation(conversation_id=conversation_id, **data.model_dump())
        db.add(reservation)
        await db.flush()
        return ReservationResponse.model_validate(reservation)


async def _reservation(
    db: AsyncSession, conversation_id: UUID, reservation_id: UUID, *, lock: bool = False
) -> Reservation:
    query = select(Reservation).where(
        Reservation.conversation_id == conversation_id, Reservation.id == reservation_id
    )
    if lock:
        query = query.with_for_update()
    reservation = await db.scalar(query.execution_options(populate_existing=True))
    if reservation is None:
        raise HTTPException(404, "Reservation not found")
    return reservation


async def get_reservation(
    db: AsyncSession, conversation_id: UUID, reservation_id: UUID
) -> ReservationResponse:
    async with db.begin():
        await _scope(db, conversation_id)
        row = await _reservation(db, conversation_id, reservation_id)
        return ReservationResponse.model_validate(row)


async def list_reservations(
    db: AsyncSession, conversation_id: UUID, limit: int, offset: int
) -> list[ReservationResponse]:
    async with db.begin():
        await _scope(db, conversation_id)
        rows = await db.scalars(
            select(Reservation).where(Reservation.conversation_id == conversation_id)
            .order_by(Reservation.created_at.desc(), Reservation.id.desc())
            .limit(limit).offset(offset)
        )
        return [ReservationResponse.model_validate(row) for row in rows]


async def confirm_reservation(
    db: AsyncSession, conversation_id: UUID, reservation_id: UUID
) -> ReservationResponse:
    async with db.begin():
        can_book = await _scope(db, conversation_id, lock=True)
        row = await _reservation(db, conversation_id, reservation_id, lock=True)
        if row.status == "confirmed":
            return ReservationResponse.model_validate(row)
        if row.status != "pending" or not can_book:
            raise HTTPException(409, "Reservation cannot be confirmed")

        # Lock the small eligible inventory in stable order. A separate SELECT
        # after any wait sees the winning transaction under READ COMMITTED.
        await db.execute(
            select(RestaurantTable.id).where(RestaurantTable.capacity >= row.party_size)
            .order_by(RestaurantTable.id).with_for_update()
        )
        _validate(row.starts_at)
        table_id = await _free_table(db, row.party_size, row.starts_at)
        if table_id is None:
            raise HTTPException(409, "No suitable table available")
        row.table_id = table_id
        row.status = "confirmed"
        try:
            await db.flush()
        except IntegrityError as exc:
            if getattr(exc.orig, "sqlstate", None) != "23505":
                raise
            raise HTTPException(409, "Table already taken") from None
        await db.refresh(row)
        return ReservationResponse.model_validate(row)


async def cancel_reservation(
    db: AsyncSession, conversation_id: UUID, reservation_id: UUID
) -> ReservationResponse:
    async with db.begin():
        await _scope(db, conversation_id, lock=True)
        row = await _reservation(db, conversation_id, reservation_id, lock=True)
        if row.status != "cancelled":
            row.status = "cancelled"
            row.table_id = None
            await db.flush()
            await db.refresh(row)
        return ReservationResponse.model_validate(row)

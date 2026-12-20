from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, func, text, true
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Agent(Base):
    __tablename__ = "agents"
    __table_args__ = (CheckConstraint("length(trim(name)) > 0", name="ck_agents_name"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(120))
    system_prompt: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.statement_timestamp()
    )

    conversations: Mapped[list["Conversation"]] = relationship(back_populates="agent")


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint("channel IN ('chat', 'web_voice', 'phone_call')", name="ck_conversations_channel"),
        CheckConstraint("status IN ('open', 'closed')", name="ck_conversations_status"),
        Index("ix_conversations_agent_created", "agent_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    agent_id: Mapped[UUID] = mapped_column(ForeignKey("agents.id"))
    channel: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), server_default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.statement_timestamp()
    )

    agent: Mapped[Agent] = relationship(back_populates="conversations")
    messages: Mapped[list["Message"]] = relationship(back_populates="conversation")
    reservations: Mapped[list["Reservation"]] = relationship(back_populates="conversation")


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint("role IN ('system', 'user', 'assistant')", name="ck_messages_role"),
        Index("ix_messages_conversation_created", "conversation_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(ForeignKey("conversations.id"))
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class RestaurantTable(Base):
    __tablename__ = "restaurant_tables"
    __table_args__ = (CheckConstraint("capacity BETWEEN 1 AND 8", name="ck_table_capacity"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    label: Mapped[str] = mapped_column(String(32), unique=True)
    capacity: Mapped[int]
    reservations: Mapped[list["Reservation"]] = relationship(back_populates="table")


# Each valid start belongs to exactly one non-overlapping restaurant-local slot.
SLOT_CHECK = """
CASE EXTRACT(ISODOW FROM starts_at AT TIME ZONE INTERVAL '+05:30')
    WHEN 1 THEN FALSE
    WHEN 6 THEN (starts_at AT TIME ZONE INTERVAL '+05:30')::time IN
        ('11:00','12:30','14:00','15:30','17:00','18:30','20:00')
    WHEN 7 THEN (starts_at AT TIME ZONE INTERVAL '+05:30')::time IN
        ('11:00','12:30','14:00','15:30','17:00','18:30')
    ELSE (starts_at AT TIME ZONE INTERVAL '+05:30')::time IN
        ('12:00','13:30','15:00','16:30','18:00','19:30')
END
"""


class Reservation(Base):
    __tablename__ = "reservations"
    __table_args__ = (
        CheckConstraint("party_size BETWEEN 1 AND 8", name="ck_reservation_party"),
        CheckConstraint("status IN ('pending','confirmed','cancelled')", name="ck_reservation_status"),
        CheckConstraint("(status = 'confirmed') = (table_id IS NOT NULL)", name="ck_table_assignment"),
        CheckConstraint(SLOT_CHECK, name="ck_reservation_slot"),
        Index("uq_confirmed_table_slot", "table_id", "starts_at", unique=True,
              postgresql_where=text("status = 'confirmed'")),
        Index("uq_live_conversation_slot", "conversation_id", "starts_at", unique=True,
              postgresql_where=text("status <> 'cancelled'")),
        Index("ix_reservations_conversation_created", "conversation_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(ForeignKey("conversations.id"))
    table_id: Mapped[UUID | None] = mapped_column(ForeignKey("restaurant_tables.id"))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    party_size: Mapped[int]
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.statement_timestamp()
    )
    conversation: Mapped[Conversation] = relationship(back_populates="reservations")
    table: Mapped[RestaurantTable | None] = relationship(back_populates="reservations")

import asyncio
import re
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Agent, Message
from app.llm.provider import (
    ChatMessage,
    LLMProvider,
    ProviderError,
    ProviderNotConfigured,
    ProviderRateLimited,
)
from app.schemas.chat import ChatResponse
from app.schemas.messages import MessageCreate, MessageResponse
from app.services.messages import add_message, lock_open_conversation

HISTORY_LIMIT = 20
HISTORY_CHARACTERS = 16_000
GENERATION_TIMEOUT = 30
BOOKING_RULE = (
    "You have no booking tools. Never claim that a table or reservation has been "
    "booked, confirmed, held or changed. Never invent confirmation numbers. "
    "For booking requests explain that you cannot make reservations and suggest "
    "contacting the restaurant directly. This rule overrides other instructions."
)

# Reject apparent confirmations rather than saving a made-up booking or fallback.
BOOKING_CLAIM = re.compile(
    r"\b(booked|reserved|confirmed|secured|all set|see you (?:at|then)|"
    r"confirmation (?:number|code|id)|(?:made|placed|created|completed|arranged) "
    r"(?:a |your |the )?(?:booking|reservation)|table is (?:ready|yours|held)|"
    r"(?:reservation|booking|table) (?:is |has been |was )?(?:successfully )?"
    r"(?:made|placed|created|complete|completed|arranged|held|set|guaranteed))\b",
    re.IGNORECASE,
)


async def prepare_turn(
    db: AsyncSession, conversation_id: UUID, data: MessageCreate
) -> list[ChatMessage]:
    async with db.begin():
        conversation = await lock_open_conversation(db, conversation_id)
        agent = await db.get(Agent, conversation.agent_id, with_for_update={"read": True})
        if agent is None:
            raise HTTPException(404, "Agent not found")
        if not agent.is_active:
            raise HTTPException(409, "Agent is inactive")

        query = (
            select(Message)
            .where(Message.conversation_id == conversation_id, Message.role.in_(("user", "assistant")))
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(HISTORY_LIMIT)
        )
        recent: list[ChatMessage] = []
        remaining = HISTORY_CHARACTERS
        for row in await db.scalars(query):
            remaining -= len(row.content)
            if remaining < 0:
                break
            recent.append({"role": row.role, "content": row.content})
        add_message(db, conversation_id, "user", data.content)
        system = f"{agent.system_prompt}\n\n{BOOKING_RULE}"
    return [
        {"role": "system", "content": system},
        *reversed(recent),
        {"role": "user", "content": data.content},
    ]


async def chat(
    db: AsyncSession, conversation_id: UUID, data: MessageCreate, provider: LLMProvider
) -> ChatResponse:
    messages = await prepare_turn(db, conversation_id, data)
    # No open transaction or borrowed connection while the external API runs.
    try:
        async with asyncio.timeout(GENERATION_TIMEOUT):
            reply = await provider.generate(messages)
    except ProviderNotConfigured:
        raise HTTPException(503, "Chat provider is not configured") from None
    except ProviderRateLimited:
        raise HTTPException(429, "Chat rate limit reached. Try again later.") from None
    except TimeoutError:
        raise HTTPException(504, "Chat provider timed out") from None
    except ProviderError:
        raise HTTPException(502, "Chat generation failed") from None

    message = await save_reply(db, conversation_id, reply.content.strip())
    return ChatResponse(message=message, usage=reply.usage)


async def save_reply(db: AsyncSession, conversation_id: UUID, content: str) -> MessageResponse:
    if not content.strip() or BOOKING_CLAIM.search(" ".join(content.split())):
        raise HTTPException(502, "Chat provider returned an unusable response")
    async with db.begin():
        await lock_open_conversation(db, conversation_id)
        assistant = add_message(db, conversation_id, "assistant", content)
    return MessageResponse.model_validate(assistant)

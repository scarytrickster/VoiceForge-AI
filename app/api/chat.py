import asyncio
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from app.api.dependencies import Database
from app.llm.groq import GroqProvider
from app.llm.provider import LLMProvider, ProviderNotConfigured
from app.schemas.chat import ChatResponse
from app.schemas.messages import MessageCreate
from app.services.chat import chat, prepare_turn
from app.services.streaming import stream_agent, stream_chat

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


class ChatStreamResponse(StreamingResponse):
    media_type = "text/event-stream"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # Detect disconnects even while waiting for the next provider chunk.
        async def transmit() -> None:
            try:
                await self.stream_response(send)
            except OSError:
                # A broken client socket can fail before http.disconnect arrives.
                return
            finally:
                await self.body_iterator.aclose()

        async with asyncio.TaskGroup() as tasks:
            sender = tasks.create_task(transmit())
            listener = tasks.create_task(self.listen_for_disconnect(receive))
            _, pending = await asyncio.wait(
                {sender, listener}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
        if self.background is not None:
            await self.background()


@router.post("/{conversation_id}/chat/stream", response_class=ChatStreamResponse)
async def send_stream(
    conversation_id: UUID,
    data: MessageCreate,
    request: Request,
    db: Database,
    provider: Annotated[LLMProvider, Depends(get_provider)],
) -> ChatStreamResponse:
    messages, allowed = await prepare_turn(db, conversation_id, data, streaming=True)
    factory = getattr(request.app.state, "session_factory", None)
    if factory is None:
        raise HTTPException(503, "Database unavailable")
    try:
        upstream = (stream_agent(provider, messages, allowed, conversation_id, factory)
                    if allowed else provider.stream(messages))
    except ProviderNotConfigured:
        raise HTTPException(503, "Chat provider is not configured") from None
    return ChatStreamResponse(
        stream_chat(conversation_id, upstream, factory),
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )

import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import asdict
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services.agent_loop import ToolProgress, agent_steps
from app.tools.reservations import ToolContext
from app.llm.provider import ProviderError, ProviderRateLimited, StreamChunk
from app.services.chat import BOOKING_CLAIM, GENERATION_TIMEOUT, save_reply


def event(name: str, **data: object) -> str:
    # JSON escapes embedded newlines so model text cannot create SSE events.
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def stream_agent(provider, messages, allowed, conversation_id, factory):
    async with factory() as db:
        steps = agent_steps(provider, messages, allowed, ToolContext(db, conversation_id), streaming=True)
        async with aclosing(steps):
            async for step in steps:
                if isinstance(step, ToolProgress):
                    yield step
                else:
                    yield StreamChunk(step.content, step.usage)


async def stream_chat(
    conversation_id: UUID,
    upstream: AsyncGenerator[StreamChunk | ToolProgress, None],
    factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[str, None]:
    yield event("start", conversation_id=str(conversation_id))
    clock = asyncio.get_running_loop().time
    started = clock()
    ttft_ms = None
    usage = None
    content = ""
    try:
        async with aclosing(upstream):
            while True:
                # Bound provider reads without cancelling an in-progress HTTP send.
                async with asyncio.timeout_at(started + GENERATION_TIMEOUT):
                    chunk = await anext(upstream, None)
                if chunk is None:
                    break
                if isinstance(chunk, ToolProgress):
                    data = {"tool": chunk.tool}
                    if chunk.ok is not None:
                        data["ok"] = chunk.ok
                    yield event(chunk.event, **data)
                    continue
                if chunk.usage is not None:
                    usage = asdict(chunk.usage)
                if not chunk.text:
                    continue
                if ttft_ms is None:
                    ttft_ms = round((clock() - started) * 1000, 2)
                content += chunk.text
                # Check across chunk boundaries before sending a matching phrase.
                if BOOKING_CLAIM.search(" ".join(content.split())):
                    raise ProviderError
                yield event("delta", text=chunk.text)
        generation_ms = round((clock() - started) * 1000, 2)
        if not content.strip():
            raise ProviderError
    except ProviderRateLimited:
        yield event("error", code="rate_limited")
        return
    except TimeoutError:
        yield event("error", code="timeout")
        return
    except Exception:
        yield event("error", code="generation_failed")
        return

    # Give a pending disconnect a chance to cancel before the final transaction.
    await asyncio.sleep(0)
    try:
        async with factory() as db:
            message = await save_reply(db, conversation_id, content)
    except HTTPException as exc:
        yield event("error", code="conversation_closed" if exc.status_code == 409 else "save_failed")
        return
    except Exception:
        yield event("error", code="save_failed")
        return

    yield event("done", message_id=str(message.id), ttft_ms=ttft_ms,
                generation_ms=generation_ms, usage=usage)

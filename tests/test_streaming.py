import asyncio
import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.chat import get_provider
from app.core.config import settings
from app.db.models import Agent, Conversation
from app.llm.groq import GroqProvider
from app.llm.provider import ProviderError, ProviderRateLimited, StreamChunk, TokenUsage
from app.main import app
from app.services import streaming

pytestmark = pytest.mark.asyncio
ID = uuid4()
URL = f"/api/v1/conversations/{ID}/chat/stream"


class FakeStream:
    def __init__(self):
        self.chunks = [
            StreamChunk(), StreamChunk("Hello"), StreamChunk("\n世界"),
            StreamChunk(usage=TokenUsage(5, 2, 7)),
        ]
        self.closed = False

    async def stream(self, messages):
        assert messages[-1] == {"role": "user", "content": "Hi"}
        try:
            for chunk in self.chunks:
                if isinstance(chunk, Exception):
                    raise chunk
                yield chunk
        finally:
            self.closed = True


def session():
    db = AsyncMock(spec=AsyncSession)
    db.__aenter__.return_value = db
    db.begin.return_value = AsyncMock()
    db.get.side_effect = [
        Conversation(id=ID, agent_id=uuid4(), status="open"),
        Agent(is_active=True, system_prompt="Be helpful."),
    ]
    db.scalars.return_value = []

    def populate(row):
        row.id = uuid4()
        row.created_at = datetime.now(UTC)

    db.add.side_effect = populate
    return db


@pytest.fixture
def sessions(monkeypatch):
    first, last = session(), session()
    factory = Mock(side_effect=[first, last])
    monkeypatch.setattr(app.state, "session_factory", factory, raising=False)
    return first, last


@pytest.fixture
def fake(monkeypatch, sessions):
    provider = FakeStream()
    monkeypatch.setitem(app.dependency_overrides, get_provider, lambda: provider)
    return provider


async def post(body=None):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.post(URL, json=body if body is not None else {"content": "Hi"})


def events(response):
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    parsed = []
    for block in response.text.strip().split("\n\n"):
        name, data = block.splitlines()
        parsed.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return parsed


async def test_stream_success(fake, sessions):
    first, last = sessions
    result = events(await post())
    assert [name for name, _ in result] == ["start", "delta", "delta", "done"]
    assert "".join(data["text"] for name, data in result if name == "delta") == "Hello\n世界"
    done = result[-1][1]
    assert 0 <= done["ttft_ms"] <= done["generation_ms"]
    assert done["usage"] == {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}
    first.add.assert_called_once()
    last.add.assert_called_once()
    row = last.add.call_args.args[0]
    assert str(row.id) == done["message_id"] and row.role == "assistant"
    assert row.content == "Hello\n世界"
    assert fake.closed
    for db in sessions:
        db.begin.return_value.__aexit__.assert_awaited_once_with(None, None, None)
        db.__aexit__.assert_awaited_once()


@pytest.mark.parametrize("chunks,code", [
    ([StreamChunk("partial"), ProviderError("private")], "generation_failed"),
    ([ProviderRateLimited()], "rate_limited"),
    ([StreamChunk("  ")], "generation_failed"),
    ([StreamChunk("Your table is boo"), StreamChunk("ked.")], "generation_failed"),
])
async def test_failed_stream(fake, sessions, chunks, code):
    fake.chunks = chunks
    response = await post()
    assert events(response)[-1] == ("error", {"code": code})
    assert "private" not in response.text and "event: done" not in response.text
    sessions[0].add.assert_called_once()
    sessions[1].begin.assert_not_called()
    assert fake.closed


async def test_commit_failure_never_sends_done(fake, sessions):
    sessions[1].begin.return_value.__aexit__.side_effect = RuntimeError("private")
    response = await post()
    assert events(response)[-1] == ("error", {"code": "save_failed"})
    assert "event: done" not in response.text and "private" not in response.text


async def test_optional_usage_and_sse_framing(fake):
    text = "Hi\n\nevent: done\ndata: {}"
    fake.chunks = [StreamChunk(text)]
    result = events(await post())
    assert [name for name, _ in result] == ["start", "delta", "done"]
    assert result[1][1]["text"] == text
    assert result[2][1]["usage"] is None


@pytest.mark.parametrize("rows,status", [
    ([None], 404),
    ([Conversation(status="closed")], 409),
    ([Conversation(status="open"), Agent(is_active=False)], 409),
    ([], 422),
])
async def test_validation_before_stream(fake, sessions, rows, status):
    sessions[0].get.side_effect = rows
    response = await post({"content": " " if status == 422 else "Hi"})
    assert response.status_code == status
    assert response.headers["content-type"].startswith("application/json")
    sessions[0].add.assert_not_called()


async def test_missing_key_before_headers(sessions, monkeypatch):
    monkeypatch.setattr(settings, "groq_api_key", None)
    assert (await post()).status_code == 503


@pytest.mark.parametrize("mode", ["disconnect", "cancel", "send_failure", "timeout"])
async def test_interruption(mode, fake, sessions, monkeypatch):
    # HTTPX buffers responses. Drive ASGI directly to interrupt a live stream.
    waiting = asyncio.Event()
    disconnect = asyncio.Event()
    bodies = []

    async def blocked(messages):
        try:
            sessions[0].__aexit__.assert_awaited_once()
            yield StreamChunk("Partial")
            waiting.set()
            await asyncio.Event().wait()
        finally:
            fake.closed = True

    fake.stream = blocked
    if mode == "timeout":
        monkeypatch.setattr(streaming, "GENERATION_TIMEOUT", 0.05)

    async def receive():
        if not bodies:
            return {"type": "http.request", "body": b'{"content":"Hi"}'}
        await disconnect.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        bodies.append(message.get("body", b""))
        if mode == "send_failure" and b"event: delta" in bodies[-1]:
            raise OSError("broken pipe")

    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
        "method": "POST", "path": URL, "query_string": b"",
        "headers": [(b"content-type", b"application/json")], "client": ("127.0.0.1", 1),
    }
    async with asyncio.timeout(3):
        task = asyncio.create_task(app(scope, receive, send))
        if mode in ("cancel", "disconnect"):
            await waiting.wait()
            assert b"event: delta" in b"".join(bodies)
        if mode == "cancel":
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            if mode == "disconnect":
                disconnect.set()
            await task
    output = b"".join(bodies)
    assert fake.closed and b"event: done" not in output
    assert (b"event: error" in output) == (mode == "timeout")
    sessions[1].begin.assert_not_called()


@pytest.mark.parametrize("finish", ["stop", "length", None])
async def test_groq_stream_without_network(monkeypatch, finish):
    monkeypatch.setattr(settings, "groq_api_key", SecretStr("offline-only"))
    monkeypatch.setattr(settings, "groq_model", "test-model")

    async def send(self, request, **kwargs):
        assert json.loads(request.content)["stream"] is True
        chunk = {
            "id": "test", "object": "chat.completion.chunk", "created": 1, "model": "test",
            "choices": [{"index": 0, "delta": {"content": "Hello"}, "finish_reason": finish}],
            "x_groq": {"usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3}},
        }
        body = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n"
        return httpx.Response(200, request=request, content=body, headers={"content-type": "text/event-stream"})

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    upstream = GroqProvider().stream([{"role": "user", "content": "Hi"}])
    if finish == "stop":
        assert [chunk async for chunk in upstream] == [StreamChunk("Hello", TokenUsage(1, 2, 3))]
    else:
        with pytest.raises(ProviderError):
            async for _ in upstream:
                pass

async def test_interleaved_groq_tool_fragments(monkeypatch):
    from app.llm.provider import ToolRequest

    monkeypatch.setattr(settings, "groq_api_key", SecretStr("offline"))
    monkeypatch.setattr(settings, "groq_model", "test")
    async def send(self, request, **kwargs):
        frames = []
        for index, identifier, name, args in [
            (1, "b", "get_restaurant_details", "{"), (0, "a", "get_restaurant_hours", '{"day":'),
            (1, None, None, "}"), (0, None, None, '"monday"}'),
        ]:
            fragment = {"index": index, "id": identifier, "function": {"name": name, "arguments": args}}
            frames.append({"tool_calls": [fragment], "content": "Fake pending ID"})
        body = ""
        for delta in frames + [{}]:
            chunk = {"id": "x", "created": 1, "model": "test", "object": "chat.completion.chunk",
                     "choices": [{"index": 0, "delta": delta, "finish_reason": None if delta else "tool_calls"}]}
            body += f"data: {json.dumps(chunk)}\n\n"
        return httpx.Response(200, request=request, content=body + "data: [DONE]\n\n",
                              headers={"content-type": "text/event-stream"})
    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    reply = await GroqProvider().stream_tool_round([], [])
    assert isinstance(reply, ToolRequest)
    assert [(c.id, c.arguments) for c in reply.calls] == [("a", '{"day":"monday"}'), ("b", "{}")]

@pytest.mark.parametrize("cancel", [False, True])
async def test_stream_tool_interruption(monkeypatch, cancel):
    from dataclasses import replace
    from app.llm.provider import ToolRequest, ToolCall
    from app.tools.registry import TOOLS

    entered, closed = asyncio.Event(), asyncio.Event()
    async def slow():
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            closed.set()
    name = "get_restaurant_details"
    monkeypatch.setitem(TOOLS, name, replace(TOOLS[name], handler=slow))
    monkeypatch.setattr(settings, "tool_timeouts", {name: 5 if cancel else 0.02})
    provider = AsyncMock()
    provider.stream_tool_round.return_value = ToolRequest((ToolCall("1", name, "{}"),))
    factory = Mock(return_value=session())
    upstream = streaming.stream_agent(provider, [], frozenset({name}), ID, factory)
    stream = streaming.stream_chat(ID, upstream, factory)
    assert "event: start" in await anext(stream)
    assert "event: tool_start" in await anext(stream)
    read = asyncio.create_task(anext(stream))
    await entered.wait()
    if cancel:
        read.cancel()
        with pytest.raises(asyncio.CancelledError):
            await read
    else:
        assert "event: tool_end" in await read
        assert '"timeout"' in await anext(stream)
    await stream.aclose()
    assert closed.is_set()
    factory.assert_called_once()

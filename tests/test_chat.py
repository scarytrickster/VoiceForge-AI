import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.chat import get_provider
from app.core.config import settings
from app.db.dependencies import get_db
from app.db.models import Agent, Conversation, Message
from app.llm.groq import GroqProvider
from app.llm.provider import (
    Completion, ProviderError, ProviderNotConfigured, ProviderRateLimited, TokenUsage,
    ToolCall, ToolRequest,
)
from app.main import app
from app.services import chat

pytestmark = pytest.mark.asyncio
ID = uuid4()
URL = f"/api/v1/conversations/{ID}/chat"


class FakeProvider:
    def __init__(self):
        self.calls = []
        self.result = Completion("Hello!", TokenUsage(10, 2, 12))

    async def generate(self, messages):
        self.calls.append(messages)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture
def provider(monkeypatch):
    fake = FakeProvider()
    monkeypatch.setitem(app.dependency_overrides, get_provider, lambda: fake)
    return fake


@pytest.fixture
def db(monkeypatch):
    session = AsyncMock(spec=AsyncSession)
    session.begin.return_value = AsyncMock()
    conversation = Conversation(id=ID, agent_id=uuid4(), status="open")
    agent = Agent(id=conversation.agent_id, is_active=True, system_prompt="Be kind.")
    session.get.side_effect = [conversation, agent, conversation]
    session.scalars.return_value = []

    def populate(row):
        row.id = uuid4()
        row.created_at = datetime.now(UTC)

    session.add.side_effect = populate
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: session)
    return session


@pytest.fixture
def client(db, provider):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def test_chat(client, provider, db):
    db.scalars.return_value = [
        Message(role="assistant", content="Second"), Message(role="user", content="First")
    ]
    async with client:
        response = await client.post(URL, json={"content": " Hi "})
    assert response.status_code == 200
    body = response.json()
    assert body["message"]["content"] == "Hello!"
    assert body["message"]["role"] == "assistant"
    assert body["usage"] == {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}
    system, *history = provider.calls[0]
    assert system["role"] == "system" and "Be kind." in system["content"]
    assert "no booking tools" in system["content"]
    assert [m["content"] for m in history] == ["First", "Second", "Hi"]
    assert [call.args[0].role for call in db.add.call_args_list] == ["user", "assistant"]


async def test_context_budget_and_optional_usage(client, provider, db):
    provider.result = Completion("Hi")
    db.scalars.return_value = [
        Message(role="user", content="latest"),
        Message(role="user", content="x" * chat.HISTORY_CHARACTERS),
    ]
    async with client:
        response = await client.post(URL, json={"content": "Hello"})
    assert response.json()["usage"] is None
    assert [m["content"] for m in provider.calls[0][1:]] == ["latest", "Hello"]


@pytest.mark.parametrize("result,status", [
    (ProviderRateLimited("sensitive"), 429), (TimeoutError("sensitive"), 504),
    (ProviderError("sensitive"), 502), (ProviderNotConfigured("sensitive"), 503),
    (Completion("  "), 502), (Completion("Your reservation is confirmed."), 502),
    (Completion("I've booked you a table for two."), 502),
    (Completion("Your reservation has been successfully made."), 502),
])
async def test_generation_failure(client, db, provider, result, status):
    provider.result = result
    async with client:
        response = await client.post(URL, json={"content": "Table for two?"})
    assert response.status_code == status
    assert "sensitive" not in response.text
    db.add.assert_called_once()
    assert db.add.call_args.args[0].role == "user"


async def test_generation_deadline(client, db, provider, monkeypatch):
    async def slow(messages):
        await asyncio.sleep(10)

    monkeypatch.setattr(chat, "GENERATION_TIMEOUT", 0.01)
    provider.generate = slow
    async with client:
        assert (await client.post(URL, json={"content": "Hi"})).status_code == 504
    db.add.assert_called_once()


@pytest.mark.parametrize("rows,status", [
    ([None], 404), ([Conversation(status="closed")], 409),
    ([Conversation(status="open"), None], 404),
    ([Conversation(status="open"), Agent(is_active=False)], 409),
])
async def test_invalid_state(client, db, provider, rows, status):
    db.get.side_effect = rows
    async with client:
        assert (await client.post(URL, json={"content": "Hi"})).status_code == status
    db.add.assert_not_called()
    assert not provider.calls


async def test_input_and_local_access(client, db, provider):
    async with client:
        for body in ({"content": " "}, {"content": "Hi", "role": "system"}):
            assert (await client.post(URL, json=body)).status_code == 422
    transport = httpx.ASGITransport(app=app, client=("192.0.2.1", 8000))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as remote:
        assert (await remote.post(URL, json={"content": "Hi"})).status_code == 403
    assert not provider.calls


async def test_missing_configuration(monkeypatch):
    monkeypatch.setattr(settings, "groq_api_key", None)
    with pytest.raises(ProviderNotConfigured):
        await GroqProvider().generate([])


@pytest.mark.parametrize("name,arguments", [
    ("get_restaurant_hours", '{"day":"someday"}'),
    ("reserve_table", '{"private":"hidden"}'),
])
async def test_rejected_tool_never_saves_an_answer(
    client, provider, db, monkeypatch, name, arguments
):
    agent_id = uuid4()
    monkeypatch.setattr(settings, "tabletalk_agent_id", agent_id)
    db.get.side_effect = [
        Conversation(id=ID, agent_id=agent_id, status="open"),
        Agent(id=agent_id, is_active=True, system_prompt="Be helpful"),
    ]
    provider.generate_with_tools = AsyncMock(
        return_value=ToolRequest((ToolCall("call", name, arguments),))
    )
    async with client:
        response = await client.post(URL, json={"content": "Hello"})
    assert response.status_code == 502 and "hidden" not in response.text
    db.add.assert_called_once()
    assert db.add.call_args.args[0].role == "user"
    assert not provider.calls


async def test_streaming_tool_agent_discards_unverified_prose(client, db, provider, monkeypatch):
    agent_id = uuid4()
    monkeypatch.setattr(settings, "tabletalk_agent_id", agent_id)
    db.get.side_effect = [
        Conversation(id=ID, agent_id=agent_id, status="open"),
        Agent(id=agent_id, is_active=True, system_prompt="Be helpful"),
    ]
    db.__aenter__.return_value = db
    db.get.side_effect = [Conversation(id=ID, agent_id=agent_id, status="open"),
                          Agent(id=agent_id, is_active=True, system_prompt="Help"),
                          Conversation(id=ID, agent_id=agent_id, status="open")]
    monkeypatch.setattr(app.state, "session_factory", lambda: db, raising=False)
    provider.stream_tool_round = AsyncMock(return_value=Completion("Pending invented-id"))
    async with client:
        response = await client.post(URL + "/stream", json={"content": "Hi"})
    assert response.status_code == 200
    assert "invented-id" not in response.text and "event: done" in response.text
    assert "haven't verified" in response.text


@pytest.mark.parametrize("status,error", [
    (200, None), (429, ProviderRateLimited), (401, ProviderNotConfigured), (500, ProviderError)
])
async def test_groq_sdk_without_network(monkeypatch, status, error):
    monkeypatch.setattr(settings, "groq_api_key", SecretStr("offline-only"))
    monkeypatch.setattr(settings, "groq_model", "test-model")
    payload = {
        "id": "test", "model": "test-model", "created": 1, "object": "chat.completion",
        "choices": [{"index": 0, "finish_reason": "stop",
                     "message": {"role": "assistant", "content": "Hi"}}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6},
    }

    async def send(self, request, **kwargs):
        return httpx.Response(status, request=request, json=payload)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    request = GroqProvider().generate([{"role": "user", "content": "Hello"}])
    if error:
        with pytest.raises(error):
            await request
    else:
        assert await request == Completion("Hi", TokenUsage(5, 1, 6))

"""Run with uv run --locked --with pgserver python -m pytest scripts/test_conversations_postgres.py."""

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import pgserver
import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.api.chat import get_provider
from app.core.config import settings
from app.db.database import create_session_factory
from app.llm.provider import Completion, ProviderError, StreamChunk, ToolCall, ToolRequest, ToolResult
from app.main import app
from app.services.chat import HISTORY_LIMIT

URL = "/api/v1/conversations"


def migrate(connection):
    scripts = ScriptDirectory.from_config(Config("alembic.ini"))
    with Operations.context(MigrationContext.configure(connection)):
        for revision in reversed(list(scripts.walk_revisions())):
            revision.module.upgrade()


@pytest.mark.asyncio
async def test_conversation_postgres(monkeypatch):
    # The URL comes exclusively from a new throwaway cluster, never DATABASE_URL.
    with TemporaryDirectory() as tmp, pgserver.get_server(Path(tmp) / "pgdata") as server:
        url = make_url(server.get_uri()).set(drivername="postgresql+asyncpg")
        engine = create_async_engine(url)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(migrate)
            monkeypatch.setattr(app.state, "session_factory", create_session_factory(engine),
                                raising=False)
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://127.0.0.1"
            ) as client:
                agent_id = await check_history(client)
                for close_first in (True, False):
                    await check_race(client, engine, agent_id, close_first)
                await check_chat(client, engine, agent_id, monkeypatch)
                await check_stream(client, engine, agent_id, monkeypatch)
                await check_tools(client, engine, monkeypatch)
        finally:
            await engine.dispose()


async def check_tools(client, engine, monkeypatch):
    agent = await client.post("/api/v1/agents", json={"name": "TableTalk", "system_prompt": "Help"})
    agent_id = agent.json()["id"]
    created = await client.post(URL, json={"agent_id": agent_id, "channel": "chat"})
    path = f"{URL}/{created.json()['id']}"

    class ToolFake:
        async def generate(self, messages):
            return Completion("Ordinary chat")

        async def generate_with_tools(self, messages, tools):
            assert engine.pool.checkedout() == 0
            if isinstance(messages[-1], ToolResult):
                assert messages[-1].output["hours"] == {"monday": "Closed"}
                return Completion("Fictional demo: closed on Monday.")
            assert all(isinstance(message, dict) for message in messages)
            if messages[-1]["content"] == "Fail":
                raise ProviderError
            return ToolRequest((ToolCall("hours", "get_restaurant_hours", '{"day":"monday"}'),))

    ToolFake.stream_tool_round = ToolFake.generate_with_tools
    monkeypatch.setitem(app.dependency_overrides, get_provider, ToolFake)
    monkeypatch.setattr(settings, "tabletalk_agent_id", None)
    ordinary = await client.post(path + "/chat", json={"content": "Hi"})
    assert ordinary.json()["message"]["content"] == "Ordinary chat"
    monkeypatch.setattr(settings, "tabletalk_agent_id", UUID(agent_id))
    streamed = await client.post(path + "/chat/stream", json={"content": "Stream"})
    assert all("event: " + name in streamed.text for name in ("tool_start", "tool_end", "done"))
    response = await client.post(path + "/chat", json={"content": "Monday?"})
    assert response.json()["message"]["content"] == "Fictional demo: closed on Monday."
    failure = await client.post(path + "/chat", json={"content": "Fail"})
    assert failure.status_code == 502
    history = (await client.get(path + "/messages")).json()
    assert [(row["role"], row["content"]) for row in history] == [
        ("user", "Hi"), ("assistant", "Ordinary chat"),
        ("user", "Stream"), ("assistant", "Fictional demo: closed on Monday."),
        ("user", "Monday?"), ("assistant", "Fictional demo: closed on Monday."),
        ("user", "Fail"),
    ]


async def check_stream(client, engine, agent_id, monkeypatch):
    created = await client.post(URL, json={"agent_id": agent_id, "channel": "chat"})
    path = f"{URL}/{created.json()['id']}"
    history = path + "/messages"

    class StreamingFake:
        async def stream(self, messages):
            incoming = messages[-1]["content"]
            assert engine.pool.checkedout() == 0
            yield StreamChunk("Hello")
            saved = (await client.get(history)).json()
            assert saved[-1]["content"] == incoming and saved[-1]["role"] == "user"
            if incoming == "Fail":
                raise ProviderError
            if incoming == "Close":
                assert (await client.post(path + "/close")).status_code == 200
            yield StreamChunk(" there")

    monkeypatch.setitem(app.dependency_overrides, get_provider, StreamingFake)
    for content, final in [("Hi", "done"), ("Fail", "error"), ("Close", "error")]:
        response = await client.post(path + "/chat/stream", json={"content": content})
        assert response.status_code == 200
        last = response.text.strip().split("\n\n")[-1]
        assert last.startswith(f"event: {final}\n")
        payload = json.loads(last.split("data: ")[1])
        if content == "Hi":
            saved = (await client.get(history)).json()
            assert saved[-1]["id"] == payload["message_id"]
        else:
            assert payload["code"] == ("generation_failed" if content == "Fail" else "conversation_closed")
    saved = (await client.get(history)).json()
    assert [(row["role"], row["content"]) for row in saved] == [
        ("user", "Hi"), ("assistant", "Hello there"), ("user", "Fail"), ("user", "Close")
    ]


async def check_history(client):
    ids = []
    for name in ("A", "B"):
        response = await client.post("/api/v1/agents", json={"name": name, "system_prompt": "Hi"})
        assert response.status_code == 201
        ids.append(response.json()["id"])

    conversations = []
    for agent, channel in zip([*ids, ids[0]], ["chat", "web_voice", "phone_call"]):
        response = await client.post(URL, json={"agent_id": agent, "channel": channel})
        assert response.status_code == 201
        conversations.append(response.json())
    first, other, latest = conversations
    assert (await client.get(URL)).json() == [latest, other, first]
    params = {"agent_id": ids[0], "limit": 1, "offset": 1}
    assert (await client.get(URL, params=params)).json() == [first]
    path = f"{URL}/{first['id']}"
    assert (await client.get(path)).json() == first
    history = path + "/messages"
    messages = []
    for content in ("Hello", "Next"):
        response = await client.post(history, json={"content": content})
        assert response.status_code == 201
        message = response.json()
        assert message["role"] == "user" and message["content"] == content
        messages.append(message)
    assert (await client.get(f"{URL}/{other['id']}/messages")).json() == []
    assert (await client.get(history + "?limit=1&offset=1")).json() == messages[1:]
    closed = (await client.post(path + "/close")).json()
    assert closed["status"] == "closed"
    assert (await client.post(path + "/close")).json() == closed
    assert (await client.post(history, json={"content": "Late"})).status_code == 409
    assert (await client.get(history)).json() == messages
    await client.patch(f"/api/v1/agents/{ids[1]}", json={"is_active": False})
    rejected = await client.post(URL, json={"agent_id": ids[1], "channel": "chat"})
    assert rejected.status_code == 409
    return ids[0]


async def check_chat(client, engine, agent_id, monkeypatch):
    created = await client.post(URL, json={"agent_id": agent_id, "channel": "chat"})
    path = f"{URL}/{created.json()['id']}"
    history = path + "/messages"
    for i in range(HISTORY_LIMIT + 1):
        assert (await client.post(history, json={"content": str(i)})).status_code == 201

    class FakeProvider:
        async def generate(self, messages):
            assert engine.pool.checkedout() == 0
            incoming = messages[-1]["content"]
            # A separate request must already see the committed user message.
            saved = (await client.get(history + "?limit=100")).json()
            assert saved[-1]["content"] == incoming
            assert messages[1:] == [
                {"role": row["role"], "content": row["content"]}
                for row in saved[-HISTORY_LIMIT - 1:]
            ]
            if incoming == "Fail":
                raise ProviderError
            if incoming == "Close":
                async with asyncio.timeout(3):
                    assert (await client.post(path + "/close")).status_code == 200
            return Completion("Hello!")

    monkeypatch.setitem(app.dependency_overrides, get_provider, FakeProvider)
    for content, status in [("Hi", 200), ("Fail", 502), ("Close", 409)]:
        response = await client.post(path + "/chat", json={"content": content})
        assert response.status_code == status
    saved = (await client.get(history + "?limit=100")).json()
    assert [(m["role"], m["content"]) for m in saved[HISTORY_LIMIT + 1:]] == [
        ("user", "Hi"), ("assistant", "Hello!"), ("user", "Fail"), ("user", "Close")
    ]


async def wait_for_blocked_queries(connection, count):
    # Observe actual lock waits instead of guessing a delay for each request.
    async with asyncio.timeout(5):
        while True:
            waiting = await connection.scalar(text(
                "SELECT count(DISTINCT pid) FROM pg_locks WHERE NOT granted"
            ))
            if waiting >= count:
                return
            await asyncio.sleep(0.01)


async def check_race(client, engine, agent_id, close_first):
    created = await client.post(URL, json={"agent_id": agent_id, "channel": "chat"})
    conversation_id = created.json()["id"]
    path = f"{URL}/{conversation_id}"
    async with asyncio.TaskGroup() as tasks:
        # Queue both HTTP requests behind a third connection, then release it.
        async with engine.begin() as gate:
            await gate.execute(
                text("SELECT id FROM conversations WHERE id = :id FOR UPDATE"),
                {"id": UUID(conversation_id)},
            )
            for index, close in enumerate((close_first, not close_first), start=1):
                if close:
                    closing = tasks.create_task(client.post(path + "/close"))
                else:
                    append = tasks.create_task(client.post(path + "/messages", json={"content": "Hi"}))
                await wait_for_blocked_queries(gate, index)
    assert closing.result().status_code == 200
    assert append.result().status_code == (409 if close_first else 201)
    assert (await client.get(path)).json()["status"] == "closed"
    history = (await client.get(path + "/messages")).json()
    assert len(history) == (0 if close_first else 1)

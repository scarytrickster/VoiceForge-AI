"""Run with uv run --locked --with pgserver python -m pytest scripts/test_conversations_postgres.py."""

import asyncio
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

from app.db.database import create_session_factory
from app.main import app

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
        finally:
            await engine.dispose()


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

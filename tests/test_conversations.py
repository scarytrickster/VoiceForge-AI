from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.dependencies import get_db
from app.db.models import Agent, Conversation
from app.main import app

URL = "/api/v1/conversations"
ID = uuid4()
PATH = f"{URL}/{ID}"
MESSAGES = PATH + "/messages"
pytestmark = pytest.mark.asyncio


@pytest.fixture
def db(monkeypatch):
    session = AsyncMock(spec=AsyncSession)
    session.begin.return_value = AsyncMock()
    session.scalars.return_value = Mock()
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: session)
    return session


@pytest.fixture
def client(db):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.fixture
def conversation():
    now = datetime.now(UTC)
    return Conversation(id=ID, agent_id=uuid4(), channel="chat", status="open",
                        created_at=now, updated_at=now)


async def test_conversation_lifecycle(client, db, conversation):
    def populate_defaults(row):
        row.id = ID
        row.created_at = row.updated_at = datetime.now(UTC)
        row.status = "open"

    db.add.side_effect = populate_defaults
    db.get.return_value = Agent(id=conversation.agent_id, is_active=True)
    async with client:
        body = {"agent_id": str(conversation.agent_id), "channel": "chat"}
        created = await client.post(URL, json=body)
        assert created.status_code == 201 and created.json()["status"] == "open"
        db.get.return_value = conversation
        db.scalars.return_value.all.return_value = [conversation]
        listed = await client.get(URL, params={"agent_id": body["agent_id"]})
        assert listed.json() == [(await client.get(PATH)).json()]
        closed = await client.post(PATH + "/close")
        assert closed.status_code == 200 and closed.json()["status"] == "closed"
        assert db.get.call_args.kwargs["with_for_update"] is True
        assert (await client.post(PATH + "/close")).json() == closed.json()
        db.flush.assert_awaited_once()


async def test_user_message_and_closed_history(client, db, conversation):
    def populate_defaults(message):
        message.id = uuid4()
        message.created_at = datetime.now(UTC)

    db.add.side_effect = populate_defaults
    db.get.return_value = conversation
    async with client:
        response = await client.post(MESSAGES, json={"content": "  Hello "})
        assert response.status_code == 201
        assert response.json()["role"] == "user" and response.json()["content"] == "Hello"
        assert db.get.call_args.kwargs["with_for_update"] is True
        conversation.status = "closed"
        assert (await client.post(MESSAGES, json={"content": "Late"})).status_code == 409
        db.add.assert_called_once()
        db.scalars.return_value.all.return_value = [db.add.call_args.args[0]]
        assert (await client.get(MESSAGES)).json() == [response.json()]


async def test_missing_resources_and_inactive_agent(client, db):
    db.get.return_value = None
    body = {"agent_id": str(uuid4()), "channel": "chat"}
    async with client:
        assert (await client.post(URL, json=body)).status_code == 404
        assert (await client.get(PATH)).status_code == 404
        assert (await client.post(PATH + "/close")).status_code == 404
        assert (await client.get(MESSAGES)).status_code == 404
        assert (await client.post(MESSAGES, json={"content": "Hi"})).status_code == 404
        db.get.return_value = Agent(is_active=False)
        assert (await client.post(URL, json=body)).status_code == 409
    db.add.assert_not_called()


@pytest.mark.parametrize("path,body", [
    (URL, {"channel": "chat"}),
    (URL, {"agent_id": str(uuid4()), "channel": "email"}),
    (URL, {"agent_id": str(uuid4()), "channel": "chat", "status": "closed"}),
    (MESSAGES, {"content": ""}),
    (MESSAGES, {"content": " \n\t"}),
    (MESSAGES, {"content": None}),
    (MESSAGES, {"content": "Hi", "role": "assistant"}),
    (MESSAGES, {"content": "Hi", "role": "system"}),
    (MESSAGES, {"content": "Hi", "conversation_id": str(uuid4())}),
])
async def test_invalid_input(client, db, path, body):
    async with client:
        assert (await client.post(path, json=body)).status_code == 422
    db.begin.assert_not_called()


async def test_invalid_query(client, db):
    async with client:
        for path in (URL + "?agent_id=bad", URL + "/bad", URL + "?limit=0",
                     MESSAGES + "?offset=-1", MESSAGES + "?limit=101"):
            assert (await client.get(path)).status_code == 422
    db.scalars.assert_not_awaited()


async def test_remote_access_forbidden(db):
    transport = ASGITransport(app=app, client=("192.0.2.1", 8000))
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for path in (URL, MESSAGES):
            assert (await client.get(path)).status_code == 403
    db.get.assert_not_awaited()

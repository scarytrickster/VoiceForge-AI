from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.dependencies import get_db
from app.db.models import Agent
from app.main import app

URL = "/api/v1/agents"
pytestmark = pytest.mark.asyncio


@pytest.fixture
def db(monkeypatch):
    session = AsyncMock(spec=AsyncSession)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: session)
    return session


@pytest.fixture
def client(db):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_create_and_deactivate(client, db):
    def refresh(agent):
        agent.id = agent.id or uuid4()
        agent.created_at = agent.updated_at = datetime.now(UTC)

    db.refresh.side_effect = refresh
    async with client:
        created = await client.post(URL, json={"name": " Demo ", "system_prompt": " Help "})
        assert created.status_code == 201
        agent = created.json()
        assert agent["name"] == "Demo" and agent["system_prompt"] == "Help"
        assert agent["is_active"] is True
        db.get.return_value = db.add.call_args.args[0]
        path = f"{URL}/{agent['id']}"
        assert (await client.get(path)).json() == agent
        changed = await client.patch(path, json={"is_active": False})
        assert changed.status_code == 200
        assert changed.json()["is_active"] is False
        assert changed.json()["system_prompt"] == "Help"
        assert (await client.delete(path)).status_code == 405
    assert db.commit.await_count == db.refresh.await_count == 2
    db.delete.assert_not_awaited()


async def test_list_agents(client, db):
    now = datetime.now(UTC)
    db.scalars.return_value = Mock()
    db.scalars.return_value.all.return_value = [
        Agent(id=uuid4(), name="A", system_prompt="Help", is_active=True,
              created_at=now, updated_at=now)
    ]
    async with client:
        response = await client.get(URL, params={"limit": 1, "offset": 2})
    assert response.status_code == 200
    assert [item["name"] for item in response.json()] == ["A"]
    db.commit.assert_not_awaited()


async def test_missing_agent(client, db):
    db.get.return_value = None
    path = f"{URL}/{uuid4()}"
    async with client:
        assert (await client.get(path)).status_code == 404
        assert (await client.patch(path, json={"name": "Demo"})).status_code == 404
    db.commit.assert_not_awaited()


@pytest.mark.parametrize("payload", [
    {}, {"name": " "}, {"name": "x" * 121}, {"system_prompt": "\n"},
    {"is_active": "false"}, {"name": None}, {"id": str(uuid4())},
    {"name": "Valid", "created_at": "yesterday"},
])
async def test_invalid_patch(client, db, payload):
    async with client:
        response = await client.patch(f"{URL}/{uuid4()}", json=payload)
    assert response.status_code == 422
    db.get.assert_not_awaited()


async def test_invalid_create_and_queries(client, db):
    async with client:
        for body in ({"name": "A"}, {"name": " ", "system_prompt": "Hi"},
                     {"name": "A", "system_prompt": " "}):
            assert (await client.post(URL, json=body)).status_code == 422
        for suffix in ("/bad-id", "?limit=0", "?limit=101", "?offset=-1", f"?offset={2**63}"):
            assert (await client.get(URL + suffix)).status_code == 422
    db.commit.assert_not_awaited()


async def test_remote_client_blocked(db):
    transport = ASGITransport(app=app, client=("192.0.2.1", 1234))
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get(URL)).status_code == 403
    db.scalars.assert_not_awaited()

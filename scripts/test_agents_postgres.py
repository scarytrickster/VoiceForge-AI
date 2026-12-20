"""Explicit integration check: uv run python -m pytest scripts/test_agents_postgres.py -q."""

from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import settings
from app.db.database import create_database_engine
from app.main import app

URL = "/api/v1/agents"


@pytest.mark.asyncio
async def test_agent_http_postgres(monkeypatch):
    if settings.environment != "development":
        pytest.skip("Agent routes require development mode")
    engine = create_database_engine()
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                # Only the private temp schema is visible to ORM queries.
                await connection.execute(text("SET LOCAL search_path TO pg_temp"))
                await connection.execute(text(
                    "CREATE TEMP TABLE agents (LIKE public.agents INCLUDING ALL) ON COMMIT DROP"
                ))
                factory = async_sessionmaker(
                    connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
                )
                monkeypatch.setattr(app.state, "session_factory", factory, raising=False)
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://127.0.0.1"
                ) as client:
                    await check_agent_routes(client)
                assert transaction.is_active
            finally:
                await transaction.rollback()
            assert await connection.scalar(text("SELECT to_regclass('pg_temp.agents') IS NULL"))
    finally:
        await engine.dispose()


async def check_agent_routes(client: AsyncClient) -> None:
    assert (await client.get(URL)).json() == []
    agents = []
    for name in ("One", "Two", "Three"):
        response = await client.post(URL, json={"name": name, "system_prompt": "Be helpful"})
        assert response.status_code == 201
        agents.append(response.json())

    # now() is fixed throughout the outer transaction, so UUIDs break the tie.
    agents.sort(key=lambda agent: UUID(agent["id"]), reverse=True)
    assert (await client.get(URL + "?limit=2")).json() == agents[:2]
    assert (await client.get(URL + "?offset=2&limit=2")).json() == agents[2:]
    path = f"{URL}/{agents[0]['id']}"
    assert (await client.get(path)).json() == agents[0]
    changes = {"name": "Edited", "is_active": False}
    response = await client.patch(path, json=changes)
    assert response.status_code == 200
    updated = response.json()
    assert updated["name"] == "Edited" and updated["is_active"] is False
    assert updated["system_prompt"] == "Be helpful"
    assert updated["updated_at"] != agents[0]["updated_at"]
    assert (await client.get(path)).json() == updated
    assert len((await client.get(URL)).json()) == 3
    assert (await client.get(f"{URL}/{uuid4()}")).status_code == 404

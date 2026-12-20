"""Run against a new local PostgreSQL cluster, never the configured DATABASE_URL."""

import asyncio
import json
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import pgserver
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from app.api.chat import get_provider
from app.core.config import settings
from app.core.restaurant import LOCAL_ZONE, SLOT
from app.db.database import create_session_factory
from app.db.models import Reservation
from app.llm.provider import Completion, ToolCall, ToolRequest, ToolResult
from app.main import app
from scripts.seed_tables import seed_tables
from scripts.test_conversations_postgres import migrate, wait_for_blocked_queries

YES = {"confirm": True}


async def conversation(client, agent_id):
    response = await client.post("/api/v1/conversations", json={"agent_id": agent_id, "channel": "chat"})
    assert response.status_code == 201
    return f"/api/v1/conversations/{response.json()['id']}/reservations"


@pytest.mark.asyncio
async def test_reservations_postgres(monkeypatch):
    with TemporaryDirectory() as tmp, pgserver.get_server(Path(tmp) / "db") as server:
        engine = create_async_engine(make_url(server.get_uri()).set(drivername="postgresql+asyncpg"))
        try:
            async with engine.begin() as connection:
                await connection.run_sync(migrate)
            factory = create_session_factory(engine)
            async with factory() as db:
                tables = await seed_tables(db)
                assert len(tables) == 6 and await seed_tables(db) == tables
            monkeypatch.setattr(app.state, "session_factory", factory, raising=False)
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://127.0.0.1"
            ) as client:
                agent = await client.post("/api/v1/agents", json={"name": "TableTalk", "system_prompt": "Hi"})
                agent_id = agent.json()["id"]
                first = await conversation(client, agent_id)
                second = await conversation(client, agent_id)
                monkeypatch.setattr(settings, "tabletalk_agent_id", None)
                assert (await client.get(first)).status_code == 404
                monkeypatch.setattr(settings, "tabletalk_agent_id", UUID(agent_id))
                now = datetime.now(LOCAL_ZONE)
                saturday = now.replace(hour=11, minute=0, second=0, microsecond=0) + timedelta(
                    days=7 + (5 - now.weekday()) % 7
                )
                await check_race(client, engine, [first, second], saturday)
                await check_tools(client, engine, first, saturday + SLOT, monkeypatch)
        finally:
            await engine.dispose()


async def check_race(client, engine, paths, start):
    slot = {"party_size": 8, "starts_at": start.isoformat()}
    path = paths[0]
    for bad in (
        {"party_size": 0}, {"party_size": 9}, {"starts_at": "2020-01-04T11:00:00+05:30"},
        {"starts_at": (start + timedelta(minutes=1)).isoformat()},
        {"starts_at": (start + timedelta(days=2)).isoformat()}, {"status": "confirmed"},
    ):
        assert (await client.post(path, json=slot | bad)).status_code == 422
    assert (await client.post(path + "/availability", json=slot)).json()["available"]
    duplicates = await asyncio.gather(*(client.post(path, json=slot) for _ in range(2)))
    assert duplicates[0].json() == duplicates[1].json()
    assert len((await client.get(path)).json()) == 1
    assert (await client.post(path, json=slot | {"party_size": 7})).status_code == 409
    rows = [(await client.post(p, json=slot)).json() for p in paths]
    assert all(r["status"] == "pending" and r["table_id"] is None for r in rows)
    urls = [f"{p}/{row['id']}" for p, row in zip(paths, rows)]
    wrong = f"{paths[1]}/{rows[0]['id']}"
    assert (await client.get(wrong)).status_code == 404
    for action in ("/confirm", "/cancel"):
        assert (await client.post(wrong + action, json=YES)).status_code == 404
        for payload in ({}, {"confirm": False}, {"confirm": "yes"}):
            assert (await client.post(urls[0] + action, json=payload)).status_code == 422

    # Both HTTP requests must be waiting on the only eight-seat table before release.
    async with asyncio.TaskGroup() as tasks:
        async with engine.begin() as gate:
            await gate.execute(text("SELECT id FROM restaurant_tables WHERE capacity=8 FOR UPDATE"))
            jobs = [tasks.create_task(client.post(url + "/confirm", json=YES)) for url in urls]
            await wait_for_blocked_queries(gate, 2)
    codes = [job.result().status_code for job in jobs]
    assert sorted(codes) == [200, 409]
    winner, loser = codes.index(200), codes.index(409)
    booked = jobs[winner].result().json()
    assert booked["status"] == "confirmed"
    assert (await client.post(urls[winner] + "/confirm", json=YES)).json() == booked
    assert not (await client.post(path + "/availability", json=slot)).json()["available"]
    adjacent = slot | {"starts_at": (start + SLOT).isoformat()}
    assert (await client.post(path + "/availability", json=adjacent)).json()["available"]

    # Bypass the service to verify the database itself rejects collisions and overlaps.
    for when, code in ((start, "23505"), (start + timedelta(minutes=15), "23514")):
        with pytest.raises(IntegrityError) as failure:
            async with engine.begin() as connection:
                await connection.execute(
                    update(Reservation).where(Reservation.id == UUID(rows[loser]["id"]))
                    .values(table_id=UUID(booked["table_id"]), starts_at=when, status="confirmed")
                )
        assert failure.value.orig.sqlstate == code
        if code == "23505":
            assert "uq_confirmed_table_slot" in str(failure.value.orig)

    cancelled = (await client.post(urls[winner] + "/cancel", json=YES)).json()
    assert cancelled["status"] == "cancelled" and cancelled["table_id"] is None
    assert (await client.post(urls[winner] + "/cancel", json=YES)).json() == cancelled
    assert (await client.post(urls[winner] + "/confirm", json=YES)).status_code == 409
    assert (await client.post(urls[loser] + "/confirm", json=YES)).status_code == 200


async def check_tools(client, engine, path, start, monkeypatch):
    slot = {"party_size": 3, "starts_at": start.isoformat()}

    class Fake:
        async def generate_with_tools(self, messages, tools):
            assert engine.pool.checkedout() == 0
            outputs = [m.output for m in messages if isinstance(m, ToolResult)]
            if not outputs:
                name, args = "check_availability", slot
            elif len(outputs) == 1:
                assert outputs[0]["available"]
                assert outputs[0]["weekday"] == "saturday"
                assert "11:00" in outputs[0]["scheduled_starts"]
                name, args = "prepare_reservation", slot
            elif len(outputs) == 2:
                assert outputs[1]["status"] == "pending"
                name, args = "get_reservation", {"reservation_id": outputs[1]["id"]}
            else:
                assert outputs[2] == outputs[1]
                return Completion("Pending request " + outputs[2]["id"])
            return ToolRequest((ToolCall(name, name, json.dumps(args)),))

    monkeypatch.setitem(app.dependency_overrides, get_provider, Fake)
    response = await client.post(path.removesuffix("/reservations") + "/chat",
                                 json={"content": "Prepare a request"})
    assert response.status_code == 200
    row = (await client.get(path)).json()[0]
    assert row["status"] == "pending" and row["id"] in response.json()["message"]["content"]
    assert (await client.get(f"{path}/{row['id']}")).json() == row
    class Followup:
        async def generate_with_tools(self, messages, tools):
            if isinstance(messages[-1], ToolResult):
                assert messages[-1].output["status"] == "pending"
                return Completion("Your request is pending.")
            assert any(row["id"] in m["content"] for m in messages if m["role"] == "assistant")
            return ToolRequest((ToolCall("lookup", "get_reservation",
                                         json.dumps({"reservation_id": row["id"]})),))

    monkeypatch.setitem(app.dependency_overrides, get_provider, Followup)
    followup = await client.post(path.removesuffix("/reservations") + "/chat",
                                 json={"content": "What is its status?"})
    assert followup.status_code == 200
    assert (await client.post(f"{path}/{row['id']}/cancel", json=YES)).json()["status"] == "cancelled"

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app import main
from app.db.dependencies import get_db


@pytest.fixture
def client():
    return AsyncClient(transport=ASGITransport(app=main.app), base_url="http://test")


@pytest.mark.asyncio
async def test_session_per_request_and_shutdown(client, monkeypatch) -> None:
    engine = Mock(spec=AsyncEngine)
    create_engine = Mock(return_value=engine)
    monkeypatch.setattr(main.settings, "database_url", SecretStr("offline"))
    monkeypatch.setattr(main, "create_database_engine", create_engine)
    sessions = []

    async def scalar(session, statement):
        assert str(statement) == "SELECT 1"
        sessions.append(session)
        if len(sessions) == 2:
            raise PoolTimeout("private connection details")
        return 1

    # Use the real factory and context manager, replacing only database I/O.
    monkeypatch.setattr(AsyncSession, "scalar", scalar)
    close = AsyncMock()
    monkeypatch.setattr(AsyncSession, "close", close)
    async with main.lifespan(main.app), client:
        ok = await client.get("/ready")
        assert ok.status_code == 200
        assert ok.json() == {"status": "ready"}
        close.assert_awaited_once()

        failed = await client.get("/ready")
        assert failed.status_code == 503
        assert failed.json() == {"detail": "Database unavailable"}
        assert close.await_count == 2
        assert sessions[0] is not sessions[1]
        assert (await client.get("/health")).status_code == 200
        engine.dispose.assert_not_awaited()

    create_engine.assert_called_once_with()
    engine.dispose.assert_awaited_once_with()
    assert main.app.state.session_factory is None


@pytest.mark.asyncio
async def test_readiness_timeout(client, monkeypatch) -> None:
    async def slow_query(statement):
        await asyncio.sleep(10)

    session = AsyncMock(spec=AsyncSession)
    session.scalar.side_effect = slow_query
    monkeypatch.setitem(main.app.dependency_overrides, get_db, lambda: session)
    monkeypatch.setattr(main, "READINESS_TIMEOUT_SECONDS", 0.02)
    async with client:
        response = await client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {"detail": "Database unavailable"}
    session.scalar.assert_awaited_once()


@pytest.mark.asyncio
async def test_unconfigured_database(client, monkeypatch) -> None:
    monkeypatch.setattr(main.settings, "database_url", None)
    async with main.lifespan(main.app), client:
        assert (await client.get("/ready")).status_code == 503
        assert (await client.get("/health")).status_code == 200


@pytest.mark.asyncio
async def test_session_acquisition_failure(client, monkeypatch) -> None:
    factory = Mock(side_effect=ConnectionError("private connection details"))
    monkeypatch.setattr(main.app.state, "session_factory", factory, raising=False)
    async with client:
        response = await client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {"detail": "Database unavailable"}

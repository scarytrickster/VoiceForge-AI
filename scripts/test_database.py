"""Run from the repository root with uv run python -m scripts.test_database."""

import asyncio

from sqlalchemy import text

from app.db.database import create_database_engine, create_session_factory


async def check_database() -> None:
    engine = create_database_engine()
    try:
        session_factory = create_session_factory(engine)
        previous_session = None
        print("Before checkout:", engine.pool.status())
        backend_ids = []
        for attempt in (1, 2):
            async with session_factory() as session:
                if session is previous_session or session.in_transaction():
                    raise RuntimeError("Expected a fresh session.")
                if await session.scalar(text("SELECT 1")) != 1:
                    raise RuntimeError("Unexpected database response.")
                print(f"Checkout {attempt}:", engine.pool.status())
                backend_ids.append(await session.scalar(text("SELECT pg_backend_pid()")))
                previous_session = session
            if session.in_transaction() or engine.pool.checkedout() != 0:
                raise RuntimeError("Session cleanup failed.")
            print(f"Return {attempt}:", engine.pool.status())

        print("Two independent sessions verified.")
        if backend_ids[0] == backend_ids[1]:
            print("Reused the same PostgreSQL backend.")
        else:
            print("Backend changed between checkouts. Reuse was not observed.")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(check_database())
    except Exception as exc:
        # Driver error messages can contain connection details.
        print(f"Database check failed ({type(exc).__name__}). Check DATABASE_URL and connectivity.")
        raise SystemExit(1) from None
    print("Database check passed. SELECT 1 returned 1.")

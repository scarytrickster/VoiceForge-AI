"""Run from the repository root with uv run python -m scripts.test_database."""

import asyncio

from sqlalchemy import text

from app.db.database import create_database_engine


async def check_database() -> None:
    engine = create_database_engine()
    try:
        print("Before checkout:", engine.pool.status())
        backend_ids = []
        for attempt in (1, 2):
            async with engine.connect() as connection:
                print(f"Checkout {attempt}:", engine.pool.status())
                if await connection.scalar(text("SELECT 1")) != 1:
                    raise RuntimeError("Unexpected database response.")
                backend_ids.append(await connection.scalar(text("SELECT pg_backend_pid()")))
            print(f"Return {attempt}:", engine.pool.status())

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

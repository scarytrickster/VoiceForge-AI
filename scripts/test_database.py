"""Run from the repository root with uv run python -m scripts.test_database."""

import asyncio

from sqlalchemy import text

from app.db.database import create_database_engine


async def check_database() -> None:
    engine = create_database_engine()
    try:
        async with engine.connect() as connection:
            result = await connection.scalar(text("SELECT 1"))
            if result != 1:
                raise RuntimeError("Unexpected database response.")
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

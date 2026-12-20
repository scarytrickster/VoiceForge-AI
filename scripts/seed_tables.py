"""Insert fictional inventory once. Existing table labels are never overwritten."""
import asyncio

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.database import create_database_engine, create_session_factory
from app.db.models import RestaurantTable
from app.schemas.reservations import RestaurantTableResponse


async def seed_tables(db: AsyncSession) -> list[RestaurantTableResponse]:
    rows = [
        {"label": f"MM-{number:02}", "capacity": capacity}
        for number, capacity in enumerate((2, 2, 4, 4, 6, 8), start=1)
    ]
    async with db.begin():
        await db.execute(insert(RestaurantTable).values(rows).on_conflict_do_nothing(index_elements=["label"]))
        tables = await db.scalars(select(RestaurantTable).order_by(RestaurantTable.label))
        return [RestaurantTableResponse.model_validate(table) for table in tables]


async def main() -> None:
    if settings.environment != "development":
        raise RuntimeError("Seeding is restricted to development")
    engine = create_database_engine()
    try:
        factory = create_session_factory(engine)
        async with factory() as db:
            tables = await seed_tables(db)
            print(f"Restaurant inventory: {len(tables)} tables")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:
        raise SystemExit(f"Table seed failed ({type(exc).__name__})") from None

import asyncio
from logging.config import fileConfig

from alembic import context
from alembic.util import CommandError
from sqlalchemy.engine import Connection

from app.core.config import settings
from app.db.database import create_database_engine
from app.db.models import Base

config = context.config
if config.config_file_name:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def migrate(connection: Connection | None = None) -> None:
    context.configure(
        connection=connection,
        dialect_name="postgresql",
        target_metadata=target_metadata,
        literal_binds=connection is None,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    if settings.environment != "development":
        raise CommandError("Online migrations are restricted to development.")
    engine = create_database_engine()
    try:
        host = engine.url.host or ""
        if not host.endswith(".neon.tech") or "-pooler" in host:
            raise CommandError("Use a direct Neon development endpoint.")
        async with engine.connect() as connection:
            await connection.run_sync(migrate)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    migrate()
else:
    try:
        asyncio.run(run_online())
    except CommandError:
        raise
    except Exception as exc:
        raise CommandError(f"Migration failed ({type(exc).__name__}).") from None

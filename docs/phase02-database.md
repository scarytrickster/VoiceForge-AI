# Phase 2 | Connecting VoiceForge AI to Neon PostgreSQL

The goal is to ask PostgreSQL for the number 1 and check that Python receives it. This tests an actual round trip without creating a table or changing any rows.

## Try it from the repository root

Keep the Neon connection string in the ignored local `.env` file under `DATABASE_URL`. An existing process environment variable takes precedence. Never paste the URL into logs, screenshots or a commit.

```powershell
uv sync --locked
uv run python -m scripts.test_database
uv run pytest -q
```

Expect `Database check passed. SELECT 1 returned 1.` from the script. Run it as a module with `-m` so Python can import the sibling `app` package. The pytest command runs the separate health test under `tests/` and needs no live database.

## Who does what?

```text
DATABASE_URL -> Pydantic Settings -> create_database_engine()
                                              |
                                              v
check_database() -> SQLAlchemy AsyncEngine -> asyncpg
                         ^                      |
                         |                      | verified TLS
                         |                      v
                    result = 1 <---------- Neon PostgreSQL
```

| Component | Role | TypeScript comparison |
| --- | --- | --- |
| PostgreSQL on Neon | Runs SQL and returns rows | The same server a Prisma app could use |
| asyncpg | Speaks PostgreSQL's network protocol and handles asynchronous I/O | Similar to the Node.js `pg` driver |
| SQLAlchemy | Provides Python APIs for managing connections and executing statements | This example resembles using Prisma's `$queryRaw` for a simple query |
| AsyncEngine | Holds the driver configuration and manages access to reusable connections | Similar to a configured `pg.Pool` with SQLAlchemy's SQL support |

The dependencies were added with `uv add "sqlalchemy[asyncio]" asyncpg`. The brackets select SQLAlchemy's optional asyncio dependencies. The locked sync installs the recorded versions on another machine.

## Read the code in execution order

### 1. Load configuration

In [config.py](../app/core/config.py), `database_url: SecretStr | None = None` lets the API start without a database. Pydantic masks the value in normal representations. The engine builder checks that it exists before calling `get_secret_value()`. That call returns sensitive plaintext, so pass it directly to the URL parser.

### 2. Prepare the driver and TLS

In [database.py](../app/db/database.py), `make_url(...)` splits the URL into its parts. The code checks the PostgreSQL scheme and sets the driver name to `postgresql+asyncpg`. The first part selects PostgreSQL's SQL dialect. The second selects the Python driver. The original environment value stays unchanged.

SQLAlchemy passes URL query options to the driver as keyword arguments. Neon URLs can include options intended for libpq, another PostgreSQL client library. The installed asyncpg driver does not accept `sslmode` or `channel_binding` as connection keywords.

The builder removes those options and any existing `ssl` query value, then passes `connect_args={"ssl": ssl.create_default_context()}`. This requires encryption, validates the server certificate against trusted authorities and checks that the hostname matches. Keep the Neon hostname intact.

**Security limitation.** Channel binding ties authentication to the TLS connection. This driver configuration cannot enforce `channel_binding=require`. Certificate and hostname verification remain active. If channel binding is mandatory for a deployment, this setup does not meet that requirement.

### 3. Create the engine

`create_async_engine(...)` returns an engine ready to obtain connections. Building it requires no network round trip, which is why `create_database_engine()` is a regular `def`. A successful construction alone says nothing about whether credentials work.

### 4. Open a connection and run SQL

In [test_database.py](../scripts/test_database.py), the central lines are

```python
async with engine.connect() as connection:
    result = await connection.scalar(text("SELECT 1"))
```

Entering `async with` obtains a connection. On this first use the driver connects and authenticates. SQLAlchemy's `text()` wraps literal SQL as an executable statement. PostgreSQL returns one row with one column. The `scalar()` method extracts the first value, so Python can compare it directly with the integer `1`.

Like TypeScript's `await`, Python's `await` lets other work run on the event loop while network I/O is pending. This script has one query. Async becomes particularly useful when several requests need to wait for independent responses.

### 5. Clean up and report the outcome

Leaving `async with` returns the connection to the engine. The `finally` block awaits `engine.dispose()` to close idle connections even if the query fails. This script owns the engine for one run, much like a short Prisma script that calls `$disconnect()` before exiting.

The `__main__` guard runs the check only when launched directly as a program. `asyncio.run()` manages the event loop. A failure prints the exception type and exits with code 1. Raw exception messages may contain sensitive connection details, so the script omits them.

## Interview practice

**Why use both SQLAlchemy and asyncpg?** SQLAlchemy manages connections and statement execution. asyncpg exchanges protocol messages with PostgreSQL.

**What does a successful SELECT 1 prove?** The configured server accepted the connection and executed a query. It does not test access to a particular table or permission to write data.

**Why can the health test pass when PostgreSQL is offline?** The health endpoint checks whether FastAPI can respond. Only the standalone connection check contacts PostgreSQL.

**Why use finally if async with already cleans up?** They own different resources. The context manager releases one connection. The script disposes of the engine's pool when its work ends.

**Does async make PostgreSQL execute the query faster?** No. It lets Python do other work while waiting for PostgreSQL.

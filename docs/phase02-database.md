# Phase 2 | Connecting VoiceForge AI to Neon PostgreSQL

The goal is to ask PostgreSQL for the number 1 and check that Python receives it. This tests an actual round trip without creating a table or changing any rows.

## Try it from the repository root

Keep the Neon connection string in the ignored local `.env` file under `DATABASE_URL`. An existing process environment variable takes precedence. Never paste the URL into logs, screenshots or a commit.

```powershell
uv sync --locked
uv run python -m scripts.test_database
uv run pytest -q
```

Expect `Database check passed. SELECT 1 returned 1.` from the script. Run it as a module with `-m` so Python can import the sibling `app` package. The pytest command runs offline tests under `tests/`. Start the API with `uv run uvicorn app.main:app` to try the probes below.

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

### 4. Create a session and run SQL

In [test_database.py](../scripts/test_database.py), the central lines are

```python
session_factory = create_session_factory(engine)
async with session_factory() as session:
    if await session.scalar(text("SELECT 1")) != 1:
        raise RuntimeError("Unexpected database response.")
```

Entering the block creates a session. The first query checks out a connection and automatically starts a transaction. SQLAlchemy's `text()` wraps literal SQL as an executable statement. PostgreSQL returns one row with one column. The `scalar()` method extracts the first value, so Python can compare it directly with the integer `1`.

Like TypeScript's `await`, Python's `await` lets other work run on the event loop while network I/O is pending. The script also reads the backend identifier before closing each session.

### 5. Clean up and report the outcome

Leaving `async with` returns the connection to the engine. The `finally` block awaits `engine.dispose()` to close idle connections even if the query fails. This script owns the engine for one run, much like a short Prisma script that calls `$disconnect()` before exiting.

The `__main__` guard runs the check only when launched directly as a program. `asyncio.run()` manages the event loop. A failure prints the exception type and exits with code 1. Raw exception messages may contain sensitive connection details, so the script omits them.

## Engine, connection and session

| Component | Job | Lifetime in this script |
| --- | --- | --- |
| Engine | Owns the driver configuration and connection pool | One per run |
| Connection | Carries SQL and results over a database connection | Borrowed for a transaction, then returned |
| Session factory | Stores the settings used to build sessions | One per engine in this example |
| AsyncSession | Tracks transaction state and, when using the ORM, loaded objects and pending changes | One per block |

In [database.py](../app/db/database.py), the factory builder returns

```python
async_sessionmaker(bind=engine, expire_on_commit=False)
```

`bind=engine` selects the existing engine and pool. Call the resulting factory each time you need a fresh session. In TypeScript terms, imagine a function that captures a shared client and returns a new object with its own state on every call.

```text
One factory bound to one engine
  First call  -> session A -> borrow connection 1 -> read -> close A -> return 1
  Second call -> session B -> borrow connection 1 -> read -> close B -> return 1
```

### Transactions and cleanup

The session starts with no transaction. After the first query, further queries in that transaction use the same connection. The script only reads data, so it needs no commit. Leaving `async with session_factory() as session` closes the session, rolls back any unfinished transaction and releases the connection, including when a query raises an exception.

For writes, explicitly call `await session.commit()` when all related operations succeed. Use `await session.rollback()` to abandon a transaction if you intend to continue using the session after an error. Closing the session cannot undo a completed commit.

Prisma's interactive `$transaction(async (tx) => ...)` also gives a block of work its own transaction context. Prisma commits when that callback succeeds. Our plain session context manager handles cleanup and leaves the commit decision to the caller.

### What expires after a commit?

By default, SQLAlchemy marks loaded ORM attributes as expired after commit. Reading one again may require a database query. Ordinary Python attribute access has no place to write `await`, so implicit loading can fail in async code. With `expire_on_commit=False`, already loaded values remain readable after commit. They can become stale if someone else changes the row. Use `await session.refresh(obj)` inside an active session when you need to reload it. This option has no effect on the integer returned by `SELECT 1`.

### Concurrent requests

Give each concurrent task its own session. Imagine two reservation requests sharing a session. While one awaits a query, the other could roll back their shared transaction or trigger a concurrent operation error. Share the factory and engine instead. Simultaneous transactions can borrow different connections, while sequential sessions can reuse one.

The script checks that the two Python session objects differ and each starts without a transaction. After each block it checks that the transaction ended and the pool has zero checkouts. That last check is appropriate here because the script owns the engine. A busy server may have other borrowers.

## How the connection pool works

Opening a PostgreSQL connection takes time because the driver sets up a network connection, negotiates TLS and authenticates. SQLAlchemy's async engine already owns a pool that can keep connections open between queries. VoiceForge configures that pool and uses the direct Neon endpoint. No extra driver pool or Neon PgBouncer is needed.

```text
One engine, two sequential checkouts

First  -> pool empty -> open connection A -> SELECT 1 -> return A
Second -> A idle     -> ping and reuse A  -> SELECT 1 -> return A
End    -> dispose engine -> close idle A
```

The script prints checkout status after the first query because creating an idle session alone does not borrow a connection.

### Development settings

Pydantic reads these variables from the environment or local `.env`. Restart the process after changing them so it builds a new engine with the updated settings.

| Variable | Default | Effect per engine |
| --- | --- | --- |
| POOL_SIZE | 5 | Keep up to five idle connections. Start empty and open them on demand. |
| MAX_OVERFLOW | 2 | Allow two additional simultaneous connections during bursts. Close excess connections as they return once five are idle. |
| POOL_TIMEOUT | 5 seconds | When all seven slots are busy, wait up to five seconds for a slot before raising a SQLAlchemy timeout. |
| POOL_PRE_PING | true | Check a previously opened connection before handing it out. |

The settings require a positive pool size and timeout. Overflow can be zero to disable extra capacity. A pool timeout limits waiting for capacity. Connecting to Neon and executing a slow query can each take longer.

A **stale connection** looks idle to Python even though the network or server has closed it. Pre-ping costs an extra round trip on reuse. If SQLAlchemy detects a disconnect, it tries to replace the connection. A database outage can still make checkout fail, and pre-ping cannot recover work interrupted mid-query.

### Read the live demonstration

Run `uv run python -m scripts.test_database`. The script checks out twice from one engine and compares `pg_backend_pid()`, the identifier of the PostgreSQL process serving each connection. Matching identifiers on this direct endpoint show reuse. A different identifier can indicate a reconnect, so the script reports reuse separately from query success.

| Stage | Idle | Checked out | Current overflow |
| --- | ---: | ---: | ---: |
| Before first use | 0 | 0 | -5 |
| First checkout | 0 | 1 | -4 |
| First return | 1 | 0 | -4 |
| Second checkout | 0 | 1 | -4 |
| Second return | 1 | 0 | -4 |

In this run, SQLAlchemy reports overflow relative to the configured size. One open connection minus five slots gives -4. This is normal. A positive value means the pool has grown beyond five. The script disposes of the engine after the last snapshot.

### Node.js comparison

| Node.js with pg | SQLAlchemy asyncio |
| --- | --- |
| Create one shared `new Pool({ max: 7 })` | Create one engine with five regular slots and two overflow slots |
| `await pool.connect()` | Enter `async with engine.connect()` |
| `client.release()` in `finally` | Exit the context manager |
| `await pool.end()` | `await engine.dispose()` |

Both examples allow seven concurrent borrowers. SQLAlchemy also lets us specify how many idle connections to retain.

### Production considerations

- Reuse an engine across requests within each worker. Calling the engine builder per request would create independent pools and lose reuse.
- Budget across workers and replicas. Four workers with one engine each could use 28 connections. Leave room for administrative access and other applications within the database limit.
- Hold a connection only while doing database work. Return it before waiting for a caller to speak or an external service to respond.
- Measure checkout wait times, timeout counts and database load before raising limits. The sequential demo checks reuse only. It does not simulate saturation or force disconnects.

## How FastAPI manages database resources

There are two lifetimes to keep separate. The application owns the engine and factory for the lifetime of a worker. Each request that asks for a session owns its own short block of database work.

```text
Worker startup -> create engine and factory -> yield control to FastAPI
    |
    +-- GET /health -> answer immediately
    |
    +-- GET /ready -> get_db -> yield one AsyncSession
    |                         -> SELECT 1 borrows a connection
    |                         -> close session and return connection
    |                         -> send 200 or 503
    |
Graceful shutdown -> finish requests -> await engine.dispose()
```

### Lifespan and shutdown

[app/main.py](../app/main.py) passes an async context manager to `FastAPI(lifespan=lifespan)`. Its code before `yield` runs once at worker startup. When a URL is configured, the worker creates an engine and saves the reusable factory on `app.state`. Importing the module opens no database connection. The first query makes the actual checkout.

During graceful shutdown, execution resumes after `yield`. The `finally` block clears the factory and awaits engine disposal, closing idle connections. Disposal cannot reclaim a connection still held by a request. Let requests finish and close their sessions first. A forced process kill can bypass Python cleanup.

### Dependency injection and yield

In the readiness handler, `Annotated[AsyncSession, Depends(get_db, scope="function")]` gives Python tools the parameter type and tells FastAPI how to supply its value. The client sends no session. FastAPI calls [get_db](../app/db/dependencies.py) and passes in the current request.

1. The dependency finds the factory on `request.app.state`. A missing factory means the database is unavailable.
2. `async with factory() as session` enters an asynchronous context manager. It can await work both on entry and on exit.
3. `yield session` pauses the async generator. Unlike `return`, it preserves the surrounding context while the handler runs. FastAPI normally caches the dependency within a single request. The next request gets a new session.
4. The first SQL statement acquires a connection and starts a transaction. Future business services must explicitly commit writes. The dependency never commits.
5. Function scope makes FastAPI resume the generator before sending the response. If the handler raises, Python delivers that exception at the yield point. Leaving the context closes the session in either case, rolling back unfinished work and returning the connection. The dependency lets handler exceptions propagate.

In Express, middleware might attach a client to a typed request and arrange cleanup separately. FastAPI declares the required resource in the handler signature and keeps acquisition and release together in the dependency. The worker-wide factory plays a similar role to a shared Node.js pool stored in `app.locals`.

### Liveness and readiness

| Request | Question | Response |
| --- | --- | --- |
| GET /health | Can the API respond? | 200 with status, service and version |
| GET /ready | Can this worker run a PostgreSQL query now? | 200 with `{"status":"ready"}` |
| GET /ready during an outage | Can this worker accept database work? | 503 with `{"detail":"Database unavailable"}` |

The five-second `asyncio.timeout` surrounds `session.scalar(text("SELECT 1"))`. It covers waiting for pool capacity, connecting, pre-ping and query execution. Cancellation and cleanup can take extra time. A missing URL, initialization failure, failed checkout, timeout or unexpected result leaves the worker unready. Restart after fixing startup configuration. An existing engine can retry a temporary outage on the next probe.

Use liveness for restart decisions and readiness to decide whether to send traffic. Restarting every worker during a database outage can make recovery harder. Each readiness probe consumes pool capacity and can wake a sleeping Neon database. Choose a probe interval and failure threshold that tolerate occasional cold starts. Keep debug mode off in production and avoid logging exception text that may contain credentials.

### Testing without Neon

[tests/test_readiness.py](../tests/test_readiness.py) exercises the real session factory with a mock engine and substitutes the SQL operation to simulate success and pool exhaustion. HTTPX's ASGI transport does not start lifespan automatically, so tests that need it enter the lifespan context explicitly.

For the timeout test, `app.dependency_overrides[get_db]` supplies a fake session with a slow query. The key is the original dependency function. Pytest's `monkeypatch` restores the mapping afterward so other tests use the normal dependency. This isolates handler behavior. Separate tests exercise the real dependency's session cleanup and verify shutdown disposal.

## Interview practice

**Why use yield instead of returning a session from inside async with?** Returning would leave the context before the handler uses the session. Yield keeps it open through the handler.

**Why does the timeout include connection checkout?** Constructing a session is lazy. The first SQL statement needs a connection, so the timeout starts before that statement.

**Why dispose the engine only on shutdown?** Requests share the pool. Disposing it after each response would throw away reusable connections.

**Why override a dependency in tests?** It lets a test control the injected object and reproduce conditions such as a slow database without network access.

**Can two independent sessions use the same database connection?** Yes, one after the other. The first returns it before the second borrows it.

**Why share the factory instead of a global session?** The factory holds common configuration. Each session owns mutable transaction state that must stay isolated from concurrent tasks.

**Does leaving a session block commit my changes?** No. This context manager closes the session. Explicitly commit writes you want to keep.

**Does expire_on_commit=False guarantee fresh data?** No. It preserves loaded values. Refresh them explicitly when needed.

**Does a size of five open five connections at startup?** No. Connections open on demand. This demonstration uses only one.

**What happens to an eighth simultaneous caller?** It waits for a return. If all seven connections stay busy for five seconds, checkout times out.

**Why might two successful checkouts use different connections?** Another caller may borrow the first connection, or pre-ping may replace a stale one.

**Why use both SQLAlchemy and asyncpg?** SQLAlchemy manages connections and statement execution. asyncpg exchanges protocol messages with PostgreSQL.

**What does a successful SELECT 1 prove?** The configured server accepted the connection and executed a query. It does not test access to a particular table or permission to write data.

**Why can the health test pass when PostgreSQL is offline?** The health endpoint answers without a database session. The readiness endpoint and standalone script check PostgreSQL separately.

**Why use finally if async with already cleans up?** They own different resources. The context manager releases one connection. The script disposes of the engine's pool when its work ends.

**Does async make PostgreSQL execute the query faster?** No. It lets Python do other work while waiting for PostgreSQL.

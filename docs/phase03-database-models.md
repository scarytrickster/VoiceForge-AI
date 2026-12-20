# Phase 3 | Agents, conversations and messages

An agent defines how the assistant should respond. A conversation belongs to one agent and records where the interaction happens. Each message belongs to one conversation. No restaurant or phone-specific tables are needed to represent this history.

## Entity relationships

```text
agents                         conversations                   messages
---------------------          -----------------------         -----------------------
id UUID PK         1 ────┐     id UUID PK           1 ────┐    id UUID PK
name                     └─ 0..* agent_id FK              └─ 0..* conversation_id FK
system_prompt                  channel                         role
is_active                      status                          content
created_at                     created_at                      created_at
updated_at                     updated_at
```

An agent can have zero or more conversations. A conversation can have zero or more messages. Each child requires exactly one parent. The database rejects a parent deletion while dependent rows exist. There is no automatic cascade delete.

## Read the models

In [models.py](../app/db/models.py), `Base` inherits from SQLAlchemy's `DeclarativeBase`. Defining subclasses registers their tables in `Base.metadata`, a Python description of the schema. Importing these classes does not create database tables.

```python
id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
agent_id: Mapped[UUID] = mapped_column(ForeignKey("agents.id"))
agent: Mapped[Agent] = relationship(back_populates="conversations")
```

- `Mapped[UUID]` tells the type checker what a loaded instance contains. SQLAlchemy infers a UUID column and makes a non-optional field required. All stored columns in this revision are NOT NULL.
- `mapped_column` configures storage. A primary key is unique. Passing the function `uuid4` makes SQLAlchemy generate a fresh random ID at insertion, typically during flush. A raw SQL client must supply its own ID. UUIDs are convenient across services but do not replace permission checks.
- `ForeignKey` makes PostgreSQL reject missing parents. `relationship` provides Python object navigation. `back_populates` links both directions, so assigning a conversation's agent also updates the agent's collection in memory.
- With an async session, load collections explicitly when querying, for example with `selectinload(Agent.conversations)`. Accessing an unloaded attribute can otherwise attempt unexpected asynchronous I/O.

### Storage rules

| Field | Rule | Reason |
| --- | --- | --- |
| Agent name | VARCHAR(120), nonempty after trimming spaces | A short display label. Names can repeat. |
| System prompt and message content | TEXT | Supports longer text without an arbitrary short limit |
| Active flag | BOOLEAN, defaults to true | New agents start active |
| Channel | chat, web_voice, phone_call | CHECK rejects unsupported channels |
| Status | open or closed, defaults to open | CHECK limits stored states |
| Role | system, user, assistant | CHECK limits who authored a message |

PostgreSQL enforces these rules for every writer. Named checks help identify which rule failed. A CHECK on allowed values alone does not reject NULL, which is why NOT NULL matters too.

### Time and indexes

PostgreSQL stores timezone-aware timestamps as instants and displays them in the session time zone. It does not retain the original time zone name. Creation timestamps and initial update timestamps default to `now()`, the transaction start time. Several inserts in one transaction may have identical creation times.

On SQLAlchemy updates to an agent or conversation, `onupdate=func.statement_timestamp()` supplies the start time of the UPDATE statement unless the caller provides a value. This is a SQLAlchemy rule, not a database trigger. Raw SQL writers must maintain `updated_at` themselves. Adding a child row alone does not update the parent. Messages have only a creation timestamp.

The indexes on `(agent_id, created_at)` and `(conversation_id, created_at)` support finding one parent's history in time order. Use an explicit ORDER BY and a tie breaker such as ID for stable output. Random UUIDs do not record the original order of simultaneous messages. Indexes consume space and add work to writes.

## Python, TypeScript and Prisma

| Python concept | Familiar comparison |
| --- | --- |
| SQLAlchemy mapped class | Prisma model with fields, keys and relations |
| Mapped type annotation | TypeScript field type, also used for SQLAlchemy mapping |
| Pydantic schema | A Zod-style runtime validator for incoming or outgoing data |
| Alembic revision | A versioned Prisma migration |

The database model describes persistence. A future API schema can expose an agent's display name while keeping its system prompt private. Pydantic can reject invalid input early. The database still enforces integrity if another program writes directly.

## How migrations work

```text
Models -> Base.metadata ─┐
                         ├─ compare -> candidate revision -> review -> upgrade
Live schema ─────────────┘                                             |
                                                     tables + alembic_version
```

[env.py](../alembic/env.py) imports all three models and sets `target_metadata` to their shared metadata. It reuses the existing asyncpg engine builder, TLS checks and application settings. The async connection's `run_sync` bridge runs Alembic's synchronous schema operations. The engine is disposed afterward. Offline SQL generation uses the PostgreSQL dialect without opening a connection.

The initial revision is [38d22c744d42](../alembic/versions/38d22c744d42_create_agents_conversations_and_messages.py). It has no parent. It was generated using Alembic's comparison API against an empty in-memory schema and reviewed using PostgreSQL SQL output. The upgrade creates parents before children. Alembic records the applied revision in its own table. The reverse migration drops tables and their data, so avoid running it against a populated database.

### Developer commands

The repository already contains Alembic and the initial revision. Run these offline checks from the repository root.

```powershell
uv sync --locked
uv run pytest -q
uv run alembic heads
uv run alembic upgrade head --sql
```

Before online commands, confirm in Neon that the direct endpoint, branch and database belong to the dedicated VoiceForge development environment. A generic database name is insufficient to identify a project. The online environment checks the development setting and direct Neon host. These checks cannot establish ownership. Keep the connection string in local settings and out of version control.

```powershell
uv run alembic current
uv run alembic upgrade head
uv run alembic current
uv run alembic check
```

The upgrade changes the configured database. Afterward, compare the applied revision from `current` with the repository revision from `heads`. Use `check` to detect changes Alembic can recognize. Inspect the constraints separately because autogeneration cannot reliably detect every CHECK change or rename.

For a future schema change, edit the model and run `uv run alembic revision --autogenerate -m "describe the change"` against a database at the previous head. Review the file before applying it. Never edit a revision already deployed to shared environments. Schedule migrations once per deployment outside FastAPI startup and plan backups before destructive work.

### Test isolation

[Model tests](../tests/test_models.py) run the initial migration against a fresh in-memory SQLite database with foreign keys enabled. They insert, reload and traverse linked objects, then exercise invalid inserts. This keeps ordinary tests independent of Neon. SQLite cannot verify PostgreSQL timestamp semantics or asyncpg behavior. For PostgreSQL integration tests, use an explicit outer transaction, savepoints for expected constraint errors and a final rollback.

## Interview questions

**Why use both a foreign key and a relationship?** PostgreSQL enforces the reference. SQLAlchemy provides convenient navigation between Python objects.

**When does a UUID become available?** With this Python default it normally appears during flush. Flush sends statements to the database without committing them.

**Why use a migration instead of relying on model imports?** A migration gives each environment the same ordered, reviewable schema changes and records which changes ran.

**Can the migration head differ from the database revision?** Yes. Head describes the newest local revision. Current describes the connected database.

**Will a raw SQL update change updated_at automatically?** No. This implementation places the update expression in SQLAlchemy-generated statements.

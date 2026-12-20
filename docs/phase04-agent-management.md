# Phase 4 | Managing agents locally

An agent stores a name, a system prompt and an active flag. This API manages that configuration. No prompt is sent to a model.

## Try the workflow

Use the migrated development database. Keep `ENVIRONMENT=development` and start the server from the repository root.

```powershell
uv run uvicorn app.main:app --host 127.0.0.1 --reload
```

Open [Swagger UI](http://127.0.0.1:8000/docs) and expand **Agents**. Manual requests persist in your development database. For an isolated run, use the integration test below.

1. Send `POST /api/v1/agents` with the JSON below. Copy the returned UUID.
2. Try `GET /api/v1/agents?limit=20&offset=0` for the first page.
3. Replace `{agent_id}` with the UUID in `GET /api/v1/agents/{agent_id}`.
4. Send `PATCH /api/v1/agents/{agent_id}` with `{"is_active": false}`. Repeat GET to see the original prompt and the new flag.

```json
{
  "name": "Welcome desk",
  "system_prompt": "Greet visitors and ask how you can help."
}
```

Only development registers these routes. The router also checks that the client IP is loopback. This API returns prompts and allows edits without authentication. Keep it off public networks, tunnels and reverse proxies. A local proxy can make remote clients appear local. Avoid storing secrets in prompts.

## Follow a request through the code

```text
HTTP request
    |
    v
FastAPI app -> /api/v1 + /agents + optional /{agent_id}
    |
    +-- check loopback, validate input, obtain session with get_db
    v
Router -> service -> AsyncSession -> PostgreSQL
    |                    |
    |             writes commit and refresh
    v
AgentResponse -> JSON response
```

[main.py](../app/main.py) uses `include_router` to mount the [APIRouter](../app/api/agents.py) under the version prefix. Think of Express's `app.use("/api/v1", router)`. Route functions handle HTTP concerns such as parameters, status codes and translating a missing result to 404. FastAPI injects the existing request-scoped session. The [service](../app/services/agents.py) performs queries and decides when to commit. It can be called without constructing an HTTP request.

### Three schemas and one table

The [Pydantic schemas](../app/schemas/agents.py) define what crosses the HTTP boundary. Like Zod in a TypeScript project, they validate actual runtime values. The [SQLAlchemy Agent](../app/db/models.py) maps Python objects to stored rows and relationships, similar to a Prisma model.

| Schema | Responsibility |
| --- | --- |
| AgentCreate | Requires name and system_prompt. Defaults is_active to true. |
| AgentUpdate | Accepts any nonempty subset of the three writable fields. |
| AgentResponse | Reads ORM attributes and returns id, name, system_prompt, is_active, created_at and updated_at. |

Text is trimmed. Names must contain 1–120 characters and prompts must contain non-whitespace text. Use JSON booleans, not strings. Unknown fields including IDs and timestamps are rejected. Response serialization leaves out relationship collections and avoids loading conversation history.

### POST, GET and PATCH

POST creates an ORM object. `db.add()` tracks it locally. `await db.commit()` flushes pending SQL and commits the transaction. `await db.refresh(agent)` then reloads database-generated values such as timestamps. A refresh failure after a successful commit cannot undo that write. Check the database before retrying a failed create.

GET by ID uses `await db.get(Agent, agent_id)`. The service returns `None` when the row is missing. Listing uses a SELECT. Neither read commits changes.

PATCH first finds the existing agent. `model_dump(exclude_unset=True)` keeps only explicitly supplied fields, including `false`. This is similar to using a validated TypeScript `Partial` object. Omitting a field preserves its value. Explicit null, an empty update and unexpected keys fail validation. SQLAlchemy updates the timestamp when it emits an UPDATE.

| HTTP status | Meaning |
| --- | --- |
| 201 | Agent created |
| 200 | List, retrieval or update succeeded |
| 403 | Client failed the loopback check |
| 404 | A valid UUID has no matching row |
| 405 | No DELETE operation exists |
| 422 | Invalid body, UUID or pagination parameters |

### Pagination and deactivation

The list response is an array. `limit` defaults to 20 and accepts 1–100. `offset` starts at zero and skips that many rows. For pages of ten use offsets 0, 10 and 20. Results sort by creation time descending and then UUID descending. The second key gives equal timestamps a consistent order. Offset pages can still shift if rows are inserted between requests.

Deactivation changes only `is_active`. The ID and conversation references survive. Inactive agents remain visible and can be reactivated by setting the flag to true. Any future code that runs agents will need to check the flag.

## Verification

```powershell
uv run pytest -q
uv run python -m pytest scripts/test_agents_postgres.py -q
```

The first command uses an overridden database dependency for agent HTTP tests. The second requires a direct development database with the migrated table and temporary table privileges. HTTPX sends requests directly to FastAPI. The test creates a temporary copy of the table structure without copying rows, restricts the search path to the temporary schema and binds sessions to one connection. Each service commit releases a savepoint. The outer transaction rolls back even on a test failure. The test also verifies that the temporary table is gone.

## Interview questions

**Why use separate create and update schemas?** A create needs all required data. A partial update needs to distinguish missing fields from supplied values.

**Why is an invalid UUID a 422 while an unknown agent is a 404?** Validation rejects malformed input before lookup. A valid UUID can reach the service and still have no matching row.

**Why sort by two columns?** PostgreSQL can give multiple inserts the same creation timestamp. The unique UUID breaks ties.

**Why use a service instead of writing queries in the route?** It keeps transaction decisions together and lets the HTTP layer focus on the request and response.

**Why avoid hard deletion?** Conversations refer to their agent by ID. Deactivation preserves that relationship and allows later reactivation.

# Phase 5 | Conversations and message history

A conversation belongs to one agent. Each message belongs to one conversation. PostgreSQL keeps the history across HTTP requests and server restarts. The API stores user text without generating a reply.

## Test the workflow in Swagger

Use a migrated development database. Manual writes below persist. For a disposable test, see [Automated verification](#automated-verification).

1. Set `ENVIRONMENT=development` and use the existing local `DATABASE_URL`. From the repository root run `uv run uvicorn app.main:app --host 127.0.0.1 --reload`.
2. Visit [Swagger UI](http://127.0.0.1:8000/docs). Expand **GET /ready**, click **Try it out**, then **Execute**. Expect 200. This checks connectivity. The existing Phase 3 migration must also be applied.
3. Under **Agents**, execute **GET /api/v1/agents** and copy an active agent's `id`. To make a dedicated example, POST `{"name":"Phase 5 demo","system_prompt":"Welcome visitors."}` to the same path.
4. Under **Conversations**, open **POST /api/v1/conversations**. Replace the placeholder in the following request with that UUID, click **Execute**, and copy the new conversation's `id` from the 201 response.

   ```json
   {"agent_id":"REPLACE_WITH_AGENT_UUID","channel":"chat"}
   ```

5. Execute **GET /api/v1/conversations** with `agent_id` set to the agent UUID, `limit=10` and `offset=0`. Then try **GET /api/v1/conversations/{conversation_id}** with the conversation UUID. Its status should be `open`.
6. Under **Messages**, execute **POST /api/v1/conversations/{conversation_id}/messages** twice. Use `{"content":"Hello"}` and then `{"content":"My second message"}`. Each response should have status 201, its own ID and `role: "user"`.
7. Execute **GET /api/v1/conversations/{conversation_id}/messages** with `limit=1` and `offset=0`, then change the offset to 1. Expect the first and second messages in that order. Omitting pagination returns the first 20.
8. Under **Conversations**, execute **POST /api/v1/conversations/{conversation_id}/close**. No request body is needed. Expect 200 and `closed`. Repeat it to verify the result stays the same.
9. Try sending another valid message. Expect 409. Retrieve history again to confirm the original messages remain. Try a blank string or an extra `role` field to see a 422 validation error.

## How resources fit together

```mermaid
stateDiagram-v2
    [*] --> Open: Active agent and valid channel
    Open --> Open: Append user message
    Open --> Closed: Close
    Closed --> Closed: Close again
    note right of Closed
        History remains readable.
        New messages receive HTTP 409.
    end note
```

The nested path `/conversations/{conversation_id}/messages` identifies which history the client wants. The path supplies the parent ID, so the message body needs only content. A client cannot redirect a message using another ID in the body or impersonate an assistant by choosing a role.

| Request outcome | HTTP status | Reason |
| --- | --- | --- |
| Conversation or message stored | 201 | A new row has been committed |
| Read or close, including a repeated close | 200 | Closing twice is safe after a retry |
| Non-loopback client in development | 403 | No authentication is available yet |
| Missing agent on creation or missing conversation on lookup | 404 | The requested parent does not exist |
| Inactive agent on creation or closed conversation on append | 409 | The current resource state prevents the operation |
| Bad UUID, invalid channel, extra input, blank content or bad pagination | 422 | FastAPI or Pydantic rejected the input |

The allowed channels are `chat`, `web_voice` and `phone_call`. They are labels only. Deactivating an agent prevents new conversations. Existing conversations retain their own status. An empty list filter result returns 200 and `[]`. Looking up history for a nonexistent parent returns 404 so a bad ID is distinguishable from an empty conversation.

## Follow a message through the application

```mermaid
sequenceDiagram
    participant C as Client
    participant R as FastAPI router
    participant S as Message service
    participant P as PostgreSQL
    C->>R: POST content to a conversation
    R->>R: Validate input and inject a request session
    R->>S: append_message(session, id, data)
    S->>P: BEGIN and SELECT conversation FOR UPDATE
    alt Missing or closed
        S->>P: ROLLBACK
        S-->>R: 404 or 409
    else Open
        S->>P: INSERT user message and COMMIT
        S-->>R: Stored message
    end
    R-->>C: JSON response
```

The [conversation router](../app/api/conversations.py) and [message router](../app/api/messages.py) declare paths, body types and status codes. The shared API dependencies supply the existing `get_db` session and pagination bounds. The development router applies one loopback check to agents, conversations and messages.

The Pydantic input schemas reject unexpected fields. Text is trimmed at both ends and must still contain at least one character. The [message service](../app/services/messages.py) sets the role to `user`. The response schema can display existing system and assistant rows too. The API exposes no operation to create those roles.

## Transactions and race conditions

A transaction groups changes so they succeed or fail together. In these services, `async with db.begin()` explicitly marks the transaction boundary. On successful exit SQLAlchemy flushes pending changes and commits. An exception triggers rollback. In contrast, `async with session_factory()` manages the session lifetime and leaves commit decisions to services.

Imagine an append reading `open`, pausing, and then inserting after another request has closed the conversation. Checking status without a lock leaves a gap between the check and the write.

Both writers now ask PostgreSQL for the same conversation row with `FOR UPDATE`. A second writer waits until the first transaction finishes. The waiting operation reads the current state under PostgreSQL's default Read Committed isolation. The service refreshes any cached ORM state during the locking read.

```mermaid
sequenceDiagram
    participant A as Close request
    participant DB as Conversation row
    participant B as Append request
    A->>DB: Lock row
    B->>DB: Request same lock and wait
    A->>DB: Set closed and commit
    DB-->>B: Grant lock and return closed row
    B->>DB: Roll back without inserting
    Note over B: Return 409
```

If append gets the lock first, its message commits before close. Both operations succeed and the message remains readable. Ordinary reads do not take this exclusive lock. Other conversations have their own rows, so they can progress independently.

The [conversation service](../app/services/conversations.py) takes a shared row lock on the agent during creation. This lets two creates proceed together while preventing an agent deactivation from changing the active flag halfway through the check. Closing an open conversation flushes the update and reloads the database-generated update time. A repeated close skips the update.

## Ordering and persistence

- Conversations sort by `created_at DESC, id DESC`. Filtering by `agent_id` happens before pagination.
- Messages sort by `created_at ASC, id ASC`. The INSERT uses PostgreSQL's `statement_timestamp()` after acquiring the lock. A transaction can start long before it gets its turn, so its start time can misrepresent message order.
- UUIDs break timestamp ties consistently. They do not encode the precise order of simultaneous events. A strict sequence would need an additional ordering mechanism.
- Both lists default to 20 rows and skip zero. The limit accepts 1–100. Offsets are nonnegative. A large offset costs work, and new rows can shift pages between requests.
- Appending inserts a message without changing the conversation's own update time. The list shows newest conversations first, regardless of recent activity.

## Express, TypeScript and Prisma comparisons

| VoiceForge | Familiar equivalent |
| --- | --- |
| Nested FastAPI router | Express route with `:conversationId` in the path |
| Pydantic channel Literal | A TypeScript string union with runtime validation |
| `get_db` | Request middleware supplying a database client |
| Service transaction with `db.begin()` | Prisma interactive `$transaction` callback |
| SQLAlchemy locking read | A parameterized PostgreSQL SELECT FOR UPDATE inside the Prisma transaction |
| SQLAlchemy limit and offset | Prisma take and skip with an explicit orderBy |

## Automated verification

```powershell
uv run --locked pytest -q
uv run --locked --with pgserver python -m pytest scripts/test_conversations_postgres.py -q
```

The offline tests replace the request session. The second command obtains a test-only PostgreSQL server through uv. It starts a fresh cluster in a temporary directory, applies the existing migration operations and injects a test factory. It never uses the development database for conversation queries. The server stops before the directory is removed.

The concurrency test holds the conversation row on a third connection. It queues the two HTTP requests in each order and waits for PostgreSQL to report blocked queries. Releasing the third connection lets the test check the response codes and final history. This exercises real database locks, which mocks and SQLite cannot verify.

## Production considerations

Keep the service bound to loopback. Do not expose it through a tunnel or proxy. Before public deployment, enforce authentication and ownership for every conversation and its history. Treat message content as private and avoid logging it. Plan retention and deletion policies before collecting real conversations.

Keep transactions short. Never hold a row lock while waiting for a person or an external service. Monitor lock waits and plan timeouts. All writers must follow the same locking rule. Direct inserts outside these services could bypass the closed-state check. A retried message POST can create duplicates, so consider idempotency keys before introducing automatic retries.

## Interview questions

**Why does a closed conversation return 409 instead of 422?** The message is valid. The stored conversation state prevents accepting it.

**Why lock the parent when inserting a child?** The parent holds the status that determines whether a child may be inserted. Closing and appending must agree on that status.

**Does async prevent races?** No. Awaiting database I/O lets other requests run. PostgreSQL coordinates writers across processes and connections.

**Why is history a separate endpoint?** It can be long. A paginated endpoint lets callers fetch only the messages they need.

**Why can a close be retried safely?** A second close returns the already closed row without editing it again.

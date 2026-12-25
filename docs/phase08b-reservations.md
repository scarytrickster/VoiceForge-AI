# Phase 8B | Restaurant reservations

Moonrise Mango is fictional. Its table inventory and reservation state are real PostgreSQL rows. No outside restaurant receives a booking.

The key design choice is that **pending requests do not hold tables**. A model can propose a reservation without consuming inventory. A person must explicitly confirm through the API. Availability can change before confirmation.

## Database design

```mermaid
erDiagram
    AGENTS ||--o{ CONVERSATIONS : owns
    CONVERSATIONS ||--o{ RESERVATIONS : scopes
    RESTAURANT_TABLES o|--o{ RESERVATIONS : assigned
    RESTAURANT_TABLES {
        uuid id PK
        string label UK
        int capacity
    }
    RESERVATIONS {
        uuid id PK
        uuid conversation_id FK
        uuid table_id FK "only while confirmed"
        int party_size
        timestamptz starts_at
        string status
        timestamptz created_at
        timestamptz updated_at
    }
```

The [models](../app/db/models.py) and [migration](../alembic/versions/c5ad0de297a7_add_restaurant_tables_and_reservations.py) agree on three states. A pending or cancelled reservation has no table assignment. Only a confirmed reservation has one. Cancellation retains the request for history and releases the assignment. The end time is always start plus 90 minutes, so the response schema derives it instead of storing a second editable time.

The [seed script](../scripts/seed_tables.py) creates MM-01 through MM-06 with capacities 2, 2, 4, 4, 6 and 8. Repeating it skips existing labels. One party uses one table. The service chooses the smallest available table that fits and breaks ties by UUID.

## Local time and validation

Supply a future ISO 8601 timestamp with an explicit offset. The [schemas](../app/schemas/reservations.py) normalize inputs to UTC. PostgreSQL stores instants in timezone-aware columns. The [shared schedule](../app/core/restaurant.py) validates the restaurant's local time in Asia/Kolkata. The tzdata package supplies the time zone database on Windows.

| Day | Local hours | Allowed local starts |
| --- | --- | --- |
| Monday | Closed | None |
| Tuesday‚ÄìThursday | 12:00‚Äì21:00 | 12:00, 13:30, 15:00, 16:30, 18:00, 19:30 |
| Friday | 12:00‚Äì22:00 | Same starts as Tuesday |
| Saturday | 11:00‚Äì22:00 | 11:00, 12:30, 14:00, 15:30, 17:00, 18:30, 20:00 |
| Sunday | 11:00‚Äì20:00 | Same starts as Saturday except 20:00 |

Slots start at opening and advance in 90-minute steps. On Friday, a 21:00 start would end after closing. A 12:15 start overlaps the 12:00 slot and is invalid. Times include seconds, so even 12:00:01 is off the grid. Party size must be a JSON integer from 1 through 8.

The database check freezes these valid local starts at UTC+05:30, India's current offset. This also works in a minimal PostgreSQL installation without the named zone files. Changes to opening hours, the slot duration or the local offset require reviewing the Python schedule and a new constraint migration together.

## Lifecycle and HTTP contract

```mermaid
stateDiagram-v2
    [*] --> pending: Prepare request
    pending --> pending: Duplicate prepare or no capacity at confirmation
    pending --> confirmed: Explicit confirm and available table
    confirmed --> confirmed: Repeat confirm
    pending --> cancelled: Explicit cancel
    confirmed --> cancelled: Explicit cancel
    cancelled --> cancelled: Repeat cancel
```

All paths below start with `/api/v1/conversations/{conversation_id}/reservations`. The [router](../app/api/reservations.py) uses the existing session dependency and the same loopback and development restrictions as chat.

| HTTP operation | Input | Outcome |
| --- | --- | --- |
| POST `/availability` | party_size and starts_at | Current availability and the slot boundaries |
| POST at the base path | Same slot input | Prepare a pending request or retrieve the matching active request |
| GET at the base path | Optional limit and offset | Newest first, including cancellations. Useful if the model fails after creating a pending row |
| GET `/{reservation_id}` | Path IDs | Retrieve one reservation in this conversation |
| POST `/{reservation_id}/confirm` | `{"confirm":true}` | Recheck and assign a table |
| POST `/{reservation_id}/cancel` | `{"confirm":true}` | Cancel a pending or confirmed request |

Successful calls return 200. Invalid data or missing explicit consent returns 422. A reservation outside the supplied conversation or a conversation outside configured TableTalk returns 404. Conflicting requests, unavailable capacity at preparation or confirmation, and trying to revive a cancelled row return 409. The availability query returns 200 with `available: false` for a valid but full slot.

## Why the tools cannot finalize a booking

```mermaid
sequenceDiagram
    participant U as User
    participant A as VoiceForge API
    participant L as LLM
    participant D as PostgreSQL
    U->>A: Ask for a table
    A->>L: Context and allowed tools
    L->>A: Request availability or preparation
    A->>D: Validate conversation and slot, prepare pending row
    D-->>A: Commit, release locks
    A->>L: Pending result and ID
    L-->>A: Explain next step
    A-->>U: Assistant reply
    U->>A: Separate confirm request with explicit true
    A->>D: Lock, recheck and assign
    D-->>A: Commit
    A-->>U: Authoritative reservation status
```

The [dispatcher](../app/tools/dispatcher.py) supplies the session and conversation ID from trusted request context. A model cannot select another conversation through tool arguments. The registered additions are `check_availability`, `prepare_reservation` and `get_reservation`. The two original information tools remain available. There is no confirm or cancel handler in the allowlist. A chat message saying ‚Äúyes‚Äù does not execute an API action.

The user message, each tool operation and the final assistant message have separate transactions. Awaiting a provider never requires holding a database lock. If generation fails after preparation, GET the reservation list before trying again. Treat the database status as authoritative. The model's wording is not a receipt.

## Race conditions and idempotency

Imagine two conversations asking for eight seats at 11:00. Both can see the last table and prepare requests. A simple read followed by an update would let both callers believe they won.

1. The [service](../app/services/reservations.py) locks the conversation and reservation to serialize changes to the same request.
2. Confirmation locks eligible inventory rows in a stable ID order. This avoids two transactions acquiring the same resources in opposite orders.
3. After any wait, a separate SELECT sees newly committed bookings under PostgreSQL's default Read Committed isolation. The loser chooses another suitable table or receives 409.
4. The partial unique index on table ID and start time applies only to confirmed rows. It is the final safeguard even when someone bypasses the service. The slot CHECK is equally important. Uniqueness alone could allow both 11:00 and 11:15.

**Idempotency** means repeating a successful action leaves the same state. A lost HTTP response can be retried using the same reservation ID. Confirming an already confirmed row returns its existing table. Cancelling twice returns the same cancelled row. Confirming after cancellation is rejected.

The second partial unique index allows one pending or confirmed row per conversation and start. Repeating preparation with the same party size returns that row. A different size conflicts. After cancellation a fresh preparation creates a new ID. Pending proposals do not expire automatically or consume seats. A past slot cannot be confirmed.

## Manual walkthrough

1. Run `uv sync --locked`. Verify the direct Neon endpoint and development branch before any migration. Review `uv run alembic current` and `uv run alembic upgrade 38d22c744d42:c5ad0de297a7 --sql`. On a database that needs this revision, apply `uv run alembic upgrade c5ad0de297a7`. Verify with `uv run alembic current` and `uv run alembic check`.
2. Run `uv run python -m scripts.seed_tables`. Keep `ENVIRONMENT=development`. Follow [Phase 8A](phase08a-tool-calling.md) to create a dedicated agent, set `TABLETALK_AGENT_ID` in the local environment and restart the server. The name alone grants no permissions.
3. Start `uv run uvicorn app.main:app --host 127.0.0.1 --reload`. In [Swagger](http://127.0.0.1:8000/docs), create a chat conversation for that agent. The direct reservation endpoints work without a Groq call.
4. In PowerShell, replace the placeholder and choose a future Saturday. This example uses 5 January 2030. These requests persist development data.

```powershell
$conversation = 'REPLACE_WITH_CONVERSATION_UUID'
$base = "http://127.0.0.1:8000/api/v1/conversations/$conversation/reservations"
$slot = '{"party_size":4,"starts_at":"2030-01-05T11:00:00+05:30"}'
Invoke-RestMethod -Method Post -Uri "$base/availability" -ContentType application/json -Body $slot
$pending = Invoke-RestMethod -Method Post -Uri $base -ContentType application/json -Body $slot
$pending
$item = "$base/$($pending.id)"
Invoke-RestMethod -Uri $item
```

5. Review the request ID, party size, time and status. Only if you want to finalize this test booking, run the following command. Repeat it to verify the same ID and assignment.

```powershell
Invoke-RestMethod -Method Post -Uri "$item/confirm" -ContentType application/json -Body '{"confirm":true}'
```

6. To explicitly cancel the test booking and release the table, run

```powershell
Invoke-RestMethod -Method Post -Uri "$item/cancel" -ContentType application/json -Body '{"confirm":true}'
Invoke-RestMethod -Uri $item
```

7. For a tool test, ask the non-streaming chat endpoint to prepare a pending request for four on a future Saturday at 12:30 India time. Include the calendar date. Retrieve the request with GET and verify it is pending. Try the confirmation endpoint with `false` to verify rejection. Streaming remains unavailable to TableTalk.

## Test isolation

```powershell
uv run --locked pytest -q
uv run --locked --with pgserver python -m pytest scripts/test_reservations_postgres.py -q
```

The integration test creates a disposable PostgreSQL cluster, applies the migrations, seeds twice and tests separate connections. A third connection locks the last eligible table until both requests are waiting. It checks for one successful booking and one conflict, then deliberately bypasses the service to test the database constraints. No live model or development reservations are needed.

## TypeScript comparison

| Python and SQLAlchemy | TypeScript and Prisma |
| --- | --- |
| Pydantic request schema | Zod input parsing with a strict object |
| AsyncSession transaction block | Interactive Prisma transaction callback |
| SQLAlchemy with_for_update | A parameterized SELECT FOR UPDATE in the same transaction |
| Partial unique index and slot check | PostgreSQL-specific migration SQL |
| ToolContext | A server-created request context, separate from the JSON body |

## Production considerations

This is a single fictional restaurant. Locking every suitable table is intentionally simple for six tables but serializes unrelated time slots that share inventory. For large venues, consider separate inventory rows per table and slot. Add ownership checks, authentication, audit history, retention and stale-request handling before public use. A loopback check and a boolean confirmation express intent in a local demo but cannot authenticate a person. Closed conversations and inactive agents cannot initiate new bookings. Retrieval and cancellation remain available while the same TableTalk UUID is configured.

## Interview questions

**Why check availability again at confirmation?** Another caller can take the table after the original availability read.

**Why use both locks and a unique index?** Locks coordinate normal writers and let the second choose a different table. The index rejects a conflicting write from any path.

**Why is pending different from a hold?** A pending row records intent only. A hold would consume capacity and require an expiry policy.

**Why keep a cancelled row?** Its ID lets a retried cancellation return a meaningful result. Removing its table assignment immediately frees inventory.

**Why is there no database lock during generation?** Model latency is unpredictable. Each database operation commits or rolls back before the next external call.

## TableTalk calendar and timeout regression

A customer was told that December 26, 2026 was Friday. It is Saturday. The hours tool previously accepted a weekday chosen by the model, so a perfectly valid tool call could look up the wrong day. The prompt also said to use ISO 8601 without distinguishing tool arguments from customer input. Each turn now supplies the restaurant-local date. For a dated question the model should supply the calendar date to the hours tool and read back its calculated weekday, hours and scheduled starts. Customers can say ìSaturday at eleven for three.î Ask for clarification if the intended date is ambiguous.

For example, the synthetic tool argument `{"local_date":"2026-12-26"}` returns Saturday and starts from 11:00 through 20:00 every 90 minutes in Asia/Kolkata. Only the availability tool checks inventory. Preparing a request persists a pending reservation. Confirmation still requires the user's explicit API action.

A tool timeout previously surfaced as ìChat generation timed out.î The handler deadline is two seconds, each Groq request allows 25 seconds, and all model/tool rounds share 30 seconds. The same symptom therefore had several possible causes. Rejected handler calls could also consume additional rounds with fresh call IDs. The loop now stops repeated identical rejected calls, and tool deadlines have a distinct HTTP 504 detail. Schema validation failures terminate the turn. Timing logs record operation, elapsed milliseconds, exception class and iteration or allowlisted tool name, without arguments, replies or credentials. Database timings cover whole service operations including acquisition and transaction completion.

A synthetic live Groq date lookup took 923 ms for its first model request, 4 ms in the hours tool and 647 ms for the final model request. It answered Saturday. This run did not reproduce the historical timeout or measure a cold Neon connection, so deadline values were retained. The disposable PostgreSQL test exercises booking and later status lookup. Run it with `uv run --locked --with pgserver python -m pytest scripts/test_reservations_postgres.py`.

### Live database tool deadline investigation

Synthetic requests on December 25 used the configured development Neon database and live Groq. Availability for two at 11 AM Asia/Kolkata on January 5, 2030 took 4.427 s on a fresh client connection and 2.561 s with the pooled connection. Fresh here means the SQLAlchemy pool was disposed before the measurement. Neon compute suspension was not measured. These single samples include connection checkout, SQL and transaction completion.

Groq invoked the availability tool in 2.362 s and the local hours tool in under 1 ms. The availability agent loop finished in 6.324 s, after which the existing reply guard rejected the generated text with HTTP 502. A separate pending creation took 4.485 s inside the database tool and 7.680 s across the agent loop. A separate session verified exactly one pending row. Both synthetic conversations and their records were cleaned up.

The former two-second tool deadline expired even for a warm database operation. Local hours and details still default to two seconds. Availability, preparation and lookup now default to ten seconds. Set individual budgets in seconds with a JSON environment value such as `TOOL_TIMEOUTS={"prepare_reservation":8}`. The enclosing 30-second generation budget still applies across all calls. Cancellation propagates and timed-out writes are never automatically replayed. Check conversation reservation history if a write outcome is unclear. These measurements identify slow service operations but do not isolate network, lock or query time, or establish a tail latency percentile.

### A pending reference with no matching reservation

Groq can finish a turn without selecting a tool. The loop used to accept that completion directly. The final booking-claim filter checked wording and did not verify a pending UUID against tool execution. That allowed text about a pending request to be saved even when no reservation row existed.

In TableTalk chat, Groq selects tools and supplies arguments. The backend now writes the customer-facing reservation receipt directly from the successful prepare or lookup result. Availability, hours and details also use backend facts, so a model completion cannot append an invented ID. A completion without evidence gets one opportunity to select a tool within the existing deadline and iteration cap. If it still supplies no evidence, chat asks for booking details or a lookup ID. Rejected business operations report the tool error. An ambiguous write timeout still requires checking history before retrying.

The regression suite and disposable PostgreSQL conversation and reservation tests passed (117 tests). In a live Groq and development Neon check, a customer asked about a table for two, then said ìYes, book that table for us please.î Both chat turns succeeded. The reply ID matched exactly one pending row in the conversation list. Explicit API confirmation and cancellation succeeded before synthetic data cleanup. Model tool selection can still miss the intended operation. In that case chat can return clarification or read-only facts without creating a reservation.

# Phase 6 | Text chat with Groq

Use `POST /api/v1/conversations/{conversation_id}/chat` to save one user message and generate one assistant reply. The existing `/messages` endpoint still just saves a user message. Calling both endpoints for the same input would store it twice.

## Set up and test in Swagger

1. Run `uv sync --locked`. Keep the API on loopback with `ENVIRONMENT=development`. Use your migrated development PostgreSQL database.
2. Obtain a key in the [Groq console](https://console.groq.com/keys). In the existing local `.env`, fill in `GROQ_API_KEY` and set `GROQ_MODEL` to a model available to your account. The example uses `openai/gpt-oss-20b`. Check the [Groq model list](https://console.groq.com/docs/models) if availability changes. Keep the real key out of source files, screenshots, requests and logs.
3. Restart the server with `uv run uvicorn app.main:app --host 127.0.0.1 --reload`. Open [Swagger UI](http://127.0.0.1:8000/docs). Click **Try it out** and **Execute** on **GET /ready**. This checks PostgreSQL only.
4. Under **Agents**, create an agent with `{"name":"Guide","system_prompt":"Answer briefly and clearly."}`. Copy the returned ID, or use an existing active agent.
5. Under **Conversations**, create a conversation with `{"agent_id":"REPLACE_WITH_AGENT_UUID","channel":"chat"}`. Copy the conversation ID.
6. Under **Chat**, open **POST /api/v1/conversations/{conversation_id}/chat**. Enter that conversation ID and send `{"content":"My favorite color is blue."}`. Expect HTTP 200 with `message.role` equal to `assistant`.
7. Use the same ID and send `{"content":"What color did I mention?"}`. Check whether the answer uses the earlier information. Generated wording varies.
8. Under **Messages**, use **GET /api/v1/conversations/{conversation_id}/messages**. Two successful turns in a fresh conversation leave four rows in chronological order.

These steps persist data, send the system prompt and selected conversation text to Groq and may consume account quota. Use synthetic data. Without a key you can run the automated tests below.

Example success response with illustrative token counts

```json
{
  "message": {
    "id": "e77e04df-6a76-4507-9a59-0e7ad8170ef2",
    "conversation_id": "71306970-944d-4090-bdfd-202a4827d425",
    "role": "assistant",
    "content": "You mentioned blue.",
    "created_at": "2026-12-20T12:00:00Z"
  },
  "usage": {"prompt_tokens": 94, "completion_tokens": 6, "total_tokens": 100}
}
```

## Provider abstraction and dependency inversion

The [provider contract](../app/llm/provider.py) describes one operation.

```python
class LLMProvider(Protocol):
    async def generate(self, messages: list[ChatMessage]) -> Completion: ...
```

A Python Protocol describes the methods a type checker expects. A class with the matching method can be used without inheriting from the protocol. This is structural typing, like a TypeScript interface with `generate(messages: ChatMessage[]): Promise<Completion>`. Python does not validate the entire contract automatically at runtime.

The [router](../app/api/chat.py) uses FastAPI's `Depends(get_provider)` to supply the [Groq adapter](../app/llm/groq.py). The [chat service](../app/services/chat.py) asks for an LLMProvider. This is dependency inversion. The business workflow defines what it needs and the adapter translates SDK results and exceptions into that contract. Tests can inject a small fake using the same method. Switching providers leaves the database workflow intact.

```mermaid
flowchart LR
    Route[Local chat route] --> Service[Chat service]
    Service --> DB[(PostgreSQL)]
    Service --> Contract[LLMProvider]
    Contract -->|Development| Groq[AsyncGroq adapter]
    Contract -->|Tests| Fake[Fake provider]
```

## One turn, two short transactions

```mermaid
sequenceDiagram
    participant C as Client
    participant S as Chat service
    participant DB as PostgreSQL
    participant L as Provider
    C->>S: POST content
    S->>DB: Lock open conversation and validate active agent
    S->>DB: Read recent history, insert user message, commit
    S->>L: Await generation with no database lock
    alt Generation fails
        S-->>C: Sanitized error, user message retained
    else Usable response
        L-->>S: Text and optional usage
        S->>DB: Lock and recheck conversation
        alt Conversation closed while waiting
            S-->>C: 409, no assistant insert
        else Still open
            S->>DB: Insert assistant message and commit
            S-->>C: 200, saved message and usage
        end
    end
```

The request still owns its AsyncSession while waiting. Finishing the first `async with db.begin()` commits the user row, returns the connection to the pool and releases row locks. The context is plain Python data. Reading history before the insert and adding the new input once avoids duplicating it. A second transaction checks that the conversation is still open before saving the answer.

This is similar to two short Prisma `$transaction` calls with an awaited network request between them. In both Python and TypeScript, awaiting I/O lets other tasks run. Awaiting does not itself release a database lock.

## Memory and token usage

Treat each LLM request as stateless. The model sees the context sent with that request. PostgreSQL stores the longer history, and the service rebuilds this ordered list for each turn.

| Role | Source and purpose |
| --- | --- |
| system | Agent prompt plus the application's rule against claiming bookings |
| user | Earlier user inputs and the current validated message |
| assistant | Earlier saved replies, so follow-up questions have context |

Clients submit only `content`. The server chooses roles. The history query takes the newest 20 prior user or assistant messages, breaks timestamp ties by UUID and keeps the most recent consecutive messages fitting 16,000 characters. It reverses these into chronological order. Older rows remain available through GET history. The system prompt and current input are separate from this budget.

A token is a model-specific piece of text. The context window limits how much input and output a model can handle together. Character limits are approximate. Large current messages or system prompts can still exceed the model's window. The Groq request caps completion tokens at 1,024. A length-truncated answer is rejected rather than saved as complete.

When provided, `prompt_tokens` covers the input, `completion_tokens` covers generation and `total_tokens` is the provider's reported total. Missing usage is returned as `null`. This API does not store token counts or calculate billing.

## Failures and boundaries

The [async Groq SDK](https://github.com/groq/groq-python) is used with a 25-second client timeout and automatic SDK retries disabled. The service gives generation a 30-second overall deadline. Avoiding hidden retries makes the waiting time and number of requests easier to understand. SDK exceptions can contain sensitive details, so callers receive fixed error messages.

| HTTP status | Meaning |
| --- | --- |
| 403 | Non-loopback client in development |
| 404 | Conversation or agent missing |
| 409 | Closed conversation or inactive agent |
| 422 | Invalid UUID, empty text or extra input fields |
| 429 | Provider rate limit reached |
| 502 | Provider failure, incomplete reply or blocked output |
| 503 | Missing provider settings, rejected credentials, unavailable model configuration or unavailable database setup |
| 504 | Generation timed out |

After the first commit, provider failures leave the user message in history without an invented reply. Check history before resending. Repeating a POST saves another user message. Requests for one conversation are not serialized during generation. Two overlapping requests can see different snapshots and finish in reverse order. Send one at a time until turn coordination is added.

There are no reservation tools. A system instruction prohibits claiming a booking. A second check rejects common English confirmation phrases before returning or storing text. This is a heuristic. It can reject harmless phrasing or miss paraphrases and other languages. A chatbot reply is never proof of a reservation.

## Automated verification

```powershell
uv run --locked pytest -q
uv run --locked --with pgserver python -m pytest scripts/test_conversations_postgres.py -q
```

The first suite substitutes a fake provider and also tests the SDK with intercepted HTTP responses. The second starts a disposable PostgreSQL server. A fake provider checks that the connection pool has zero checkouts, reads the committed input through another HTTP request and tests closing during generation. Neither test needs a real Groq key.

## Interview questions

**Why commit before generation?** It keeps the user's message durable through a provider outage and frees scarce database connections while waiting.

**Why read the conversation twice?** A concurrent request could close it while generation is running. The second locked check protects the closed state.

**Why keep a history limit when the database stores everything?** Sending the full history increases latency and input tokens, and eventually exceeds the model's context window.

**How does a Protocol help with testing?** A fake can provide a predictable reply or raise a known error without using the SDK, network or a paid account.

**What is the difference between a rate limit and a timeout?** A rate limit means the provider is restricting request volume. A timeout means the client stopped waiting for a result.

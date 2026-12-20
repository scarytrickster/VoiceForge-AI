# Phase 8A | Local function calling with TableTalk

This guide describes the original two read-only tools. [Phase 8B](phase08b-reservations.md) extends the registry with availability, pending requests and reservation lookup. Confirmation and cancellation remain outside the tool registry.

TableTalk can look up two facts about **Moonrise Mango**, a fictional restaurant. The fixtures are local Python data. No real restaurant is contacted, and there is no function for creating or changing a booking.

## Try it in Swagger

1. Use the [development database and Groq setup](phase06-llm-integration.md). Run `uv run uvicorn app.main:app --host 127.0.0.1 --reload` and open [Swagger UI](http://127.0.0.1:8000/docs).
2. Create a dedicated agent with **POST /api/v1/agents**. For example, send `{"name":"TableTalk","system_prompt":"Answer restaurant questions briefly."}`. Copy the active agent's UUID. An existing dedicated agent also works.
3. Add the following setting to your local `.env`, replacing the placeholder with that UUID. Keep your key private.

   ```dotenv
   TABLETALK_AGENT_ID=REPLACE_WITH_AGENT_UUID
   ```

4. Restart the server. The settings object loads at startup. Use **POST /api/v1/conversations** with `{"agent_id":"REPLACE_WITH_AGENT_UUID","channel":"chat"}`. Copy the conversation ID.
5. Use **POST /api/v1/conversations/{conversation_id}/chat** and send `{"content":"What time do you open on Saturday and what cuisine do you serve?"}`. Expect a fictional restaurant answer mentioning 11:00 in Asia/Kolkata and Coastal Indian cuisine. Try asking about Monday, when it is closed. Wording and tool choices can vary.
6. Check **GET /api/v1/conversations/{conversation_id}/messages**. Each successful turn should add one user row and one assistant row. The intermediate tool calls stay private to the turn.
7. Try the same conversation with **POST /api/v1/conversations/{conversation_id}/chat/stream**. Expect HTTP 409 and no new row. The streaming implementation cannot execute tools yet. Other agents retain ordinary JSON chat and SSE.
8. Remove or comment out `TABLETALK_AGENT_ID` and restart to disable the demo. Renaming an agent does not grant or revoke access. Only the configured UUID matters.

Groq's [tool support matrix](https://console.groq.com/docs/tool-use/overview) lists the tested model `openai/gpt-oss-20b` for local tool use and indicates that it does not support parallel tool use. This implementation runs handlers sequentially. Check that matrix before switching models. Live turns use account quota and may involve several model requests.

## What is a function call?

The model can return a text answer or a structured request for the application to look something up. It only sees tool names, descriptions and input schemas. The backend decides whether a handler may run. A user typing a function name into chat cannot directly invoke Python.

For example, the following is an illustrative model response, not an HTTP body for the chat endpoint.

```json
{
  "id": "call_1",
  "type": "function",
  "function": {
    "name": "get_restaurant_hours",
    "arguments": "{\"day\":\"monday\"}"
  }
}
```

The arguments field is a string containing JSON. The dispatcher parses it as an object. The application sends the original assistant call and then a tool message whose `tool_call_id` is `call_1`. The ID tells the model which request produced the result. The result contains the fictional restaurant name, time zone and `{"monday":"Closed"}` in the hours field.

## Registry, schemas and dispatcher

| Component | Responsibility |
| --- | --- |
| [Restaurant tools](../app/tools/restaurant.py) | Define Pydantic inputs and two async handlers that read fictional data |
| [Registry](../app/tools/registry.py) | Associate each name with a description, input type and handler. Keep the TableTalk allowlist explicit |
| [Dispatcher](../app/tools/dispatcher.py) | Check permission, validate the arguments and run the handler with a deadline |
| [Provider contract](../app/llm/provider.py) | Represent a final completion, a group of tool calls and the result of a single call |
| [Groq adapter](../app/llm/groq.py) | Translate between these Python objects and the Groq SDK's function and tool message formats |
| [Execution loop](../app/services/agent_loop.py) | Repeat model requests and local tool executions within the turn budget |
| [Chat service](../app/services/chat.py) | Choose the agent's permissions, prepare context and save the final validated text |

JSON Schema describes the shape of a JSON value. The registry uses `model_json_schema()` to derive that description from the same Pydantic class used at execution time. For example, the details tool takes an empty object. Its essential schema is

```json
{"type":"object","properties":{},"additionalProperties":false}
```

The hours tool accepts an optional `day` from the lowercase weekdays or `all`. An empty object returns the full week. The model can see that list, but it can still send invalid input. The dispatcher calls `model_validate_json(..., strict=True)` before passing validated values to the handler. Input such as `{"day":"tomorrow"}`, a number or an extra field fails. The handler is looked up in a fixed dictionary. Model output is never evaluated as code.

Registration and permission are separate. A future handler added to the registry stays inaccessible to TableTalk until explicitly allowlisted. The same allowlist filters outgoing definitions and gates incoming requests.

## The agent loop

```mermaid
flowchart TD
    A[Validate agent and conversation] --> B[Commit user message and release connection]
    B --> C{Configured TableTalk UUID?}
    C -->|No| D[Ordinary generation]
    C -->|Yes| E[Send context and permitted definitions]
    E --> F{Model output}
    F -->|Final answer| G[Validate response and recheck open conversation]
    F -->|Calls| H{Within budgets and valid IDs?}
    H -->|No| X[Fail without assistant row]
    H -->|Yes| I[Allowlist and validate inputs]
    I -->|Rejected| X
    I -->|Valid| J[Await read-only handler]
    J --> K[Append matching results in memory]
    K --> E
    D --> G
    G --> L[Commit final assistant message]
```

The model uses automatic tool selection. It can answer a greeting directly. The TableTalk prompt instructs it to consult the tools for restaurant facts and label the restaurant as fictional. A prompt alone cannot prove that every answer is grounded in a lookup. A failed tool request stops the turn without a fallback answer.

```mermaid
sequenceDiagram
    participant Chat
    participant Model
    participant Dispatcher
    Chat->>Model: Question, context and tool definitions
    Model-->>Chat: Request hours with ID a
    Chat->>Dispatcher: Validate and run hours
    Dispatcher-->>Chat: Saturday 11:00–22:00
    Chat->>Model: Previous messages, request a and result a
    Model-->>Chat: Request details with ID b
    Chat->>Dispatcher: Validate and run details
    Dispatcher-->>Chat: Coastal Indian
    Chat->>Model: Continue with request b and result b
    Model-->>Chat: Final text
```

There is no open database transaction while waiting for the provider or tools. The first transaction saves the user input. The second locks the conversation briefly, checks that it is still open and saves the final assistant text. The next turn gets ordinary saved messages, so a tool result is not a permanent fact cache.

## Execution limits and failures

| Limit or failure | Behavior |
| --- | --- |
| Five model requests per turn | The fifth must produce a final answer. A further tool request is rejected before dispatch. |
| Six total tool calls | Bounds batches even if the provider returns several calls per request |
| Two seconds per handler | Cooperative async timeout, HTTP 504 on expiry |
| Thirty seconds for the entire generation loop | Includes model calls and local tools. Timeout returns 504. |
| Unknown or unauthorized tool, malformed arguments, duplicate call ID or exhausted budget | HTTP 502 with a fixed message. No tool arguments are exposed. |
| Provider failure, rate limit or missing configuration | Existing HTTP 502, 429 or 503 handling applies |
| Closed conversation | HTTP 409. No late assistant insert. |

Token counts are summed across all model requests when every response includes usage. Otherwise usage is null. Repeated rounds resend the context and can increase cost. After a generation failure the user message stays saved, so check history before retrying.

## TypeScript and LangGraph comparisons

| VoiceForge | TypeScript analogy |
| --- | --- |
| Python Protocol | Interface describing methods a provider must implement |
| Completion or ToolRequest | A union narrowed by checking which result was returned |
| Registry dictionary | A Map of names to metadata, validators and async functions |
| Pydantic validation | Runtime Zod parsing of untrusted JSON |
| Awaited handler | A function returning a Promise |

In LangGraph the model and tool executor could be nodes, the accumulated messages could be state, and the decision to continue or finish could be a conditional edge. Here the same control flow fits in a bounded Python loop. There is no graph dependency, persistent checkpoint or resumable execution.

## Tests and production considerations

```powershell
uv run --locked pytest -q
uv run --locked --with pgserver python -m pytest scripts/test_conversations_postgres.py -q
```

The offline tests use scripted model replies and intercepted SDK requests. The second command starts disposable PostgreSQL and verifies opt-in, persistence, failure behavior and connection release. Neither needs live model calls.

Keep the routes on loopback in development. The UUID setting is a capability switch, not user authentication. Before exposing real tools, check ownership and authorization on each invocation, limit result sizes, protect logs, and treat tool results as untrusted data. Async timeouts require cooperative handlers. Blocking work would need separate isolation. Future writes would need explicit confirmation and idempotency controls. Concurrent chat turns can still finish out of order.

## Interview questions

**Who executes a local tool?** Python executes an allowlisted handler. The model supplies a proposed name and arguments.

**Why validate twice, once with a schema and once in Python?** The schema guides generation. Runtime validation protects the handler even when a provider or caller sends bad input.

**Why keep call IDs?** They associate each tool result with its original request, including when a round contains multiple calls.

**Why limit both iterations and calls?** One model request can propose multiple operations. Bounding only the round count leaves the total work unbounded.

**Why reject streaming for TableTalk?** The current SSE path handles text chunks only. It cannot reconstruct and validate streamed tool arguments. Rejecting it before persistence prevents an accidental tool-free answer or duplicate user input.

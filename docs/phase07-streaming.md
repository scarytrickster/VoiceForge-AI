# Phase 7 | Streaming chat over HTTP

The existing `POST /api/v1/conversations/{conversation_id}/chat` returns one JSON document. Add `/stream` to that path to receive text as it is generated. Both routes save the user message. Choose one per turn to avoid duplicates.

## Watch a stream in Windows PowerShell

1. Follow the [Groq setup](phase06-llm-integration.md). Keep the server on loopback in development. Use a migrated database, a configured Groq model and an API key stored locally in `.env`.
2. Run `uv run uvicorn app.main:app --host 127.0.0.1`. In [Swagger UI](http://127.0.0.1:8000/docs), use an active agent to create an open chat conversation and copy the conversation UUID.
3. Open a second PowerShell window. Replace the placeholder below with that UUID. This request persists messages, sends context to Groq and may use account quota. Use synthetic input.

```powershell
$id = 'REPLACE_WITH_CONVERSATION_UUID'
$url = "http://127.0.0.1:8000/api/v1/conversations/$id"
$body = '{"content":"Explain the water cycle in five short steps."}'
$body | curl.exe -N -i -H "Content-Type: application/json" -H "Accept: text/event-stream" --data-binary '@-' "$url/chat/stream"
```

4. Look for a 200 response and `Content-Type: text/event-stream`. The `-N` flag disables curl's output buffering. The pipe and `@-` pass JSON through standard input so PowerShell preserves the double quotes. Swagger and other HTTP clients may display everything at once.
5. After `done`, run `Invoke-RestMethod "$url/messages?limit=100"` to check history. For a long conversation paginate to the latest rows. To try cancellation, send a longer request and press Ctrl+C while text is arriving. A user row can remain without an assistant reply. If the connection breaks during the final commit, check history before retrying.

## What travels over the wire

Server-Sent Events (SSE) is a UTF-8 text format sent over an HTTP response. Each event has a name, JSON data and a terminating blank line. Here is an illustrative successful response body.

```text
event: start
data: {"conversation_id":"71306970-944d-4090-bdfd-202a4827d425"}

event: delta
data: {"text":"Hello"}

event: delta
data: {"text":" there!"}

event: done
data: {"message_id":"e77e04df-6a76-4507-9a59-0e7ad8170ef2","ttft_ms":240.3,"generation_ms":490.8,"usage":{"prompt_tokens":45,"completion_tokens":3,"total_tokens":48}}

```

| Event | Client behavior |
| --- | --- |
| start | The user message is committed. Start displaying a pending reply. |
| delta | Append `text` exactly, preserving spaces. Text is provisional. |
| done | The assistant message committed. Keep its ID and metrics. Usage can be null. |
| error | Stop displaying the draft as a complete response. Check history before retrying. |

For example, a provider timeout can end the response with

```text
event: error
data: {"code":"timeout"}

```

Other error codes include `rate_limited`, `generation_failed`, `conversation_closed` and `save_failed`. Raw exception text is excluded. A broken network connection might deliver neither terminal event. Never infer success just because the HTTP body ended.

Before the headers are sent, validation works like the JSON endpoint. Examples include 422 for blank content, 404 for a missing conversation, 409 for an inactive agent or closed conversation, and 503 for missing configuration. The user message is committed before the Groq configuration check, so a configuration failure can still leave it in history. Once the HTTP response starts, its status is fixed. Later failures use the SSE error event when the connection is still writable.

## Generators in small steps

A regular function returns a result once. A generator pauses at each `yield` and remembers its local variables until the caller asks for the next item.

```python
def pieces():
    yield "Hello"
    yield " there"

for piece in pieces():
    print(piece, end="")
```

An async generator can wait for I/O between pieces without occupying the event loop while it waits.

```python
import asyncio

async def pieces():
    yield "Hello"
    await asyncio.sleep(0.2)
    yield " there"

async def main():
    async for piece in pieces():
        print(piece, end="", flush=True)

asyncio.run(main())
```

The provider protocol declares `stream()` as a function returning an async generator. Call it directly. A consumer uses `async for` to await successive values. Calling `await anext(generator, None)` asks for just one value, returning None at exhaustion. The service uses this form to put the deadline around provider reads and keep it outside HTTP writes.

## Request and database lifecycle

```mermaid
sequenceDiagram
    participant C as HTTP client
    participant A as FastAPI
    participant D as PostgreSQL
    participant G as Groq
    C->>A: POST content
    A->>D: Check conversation and agent, read context, insert user
    D-->>A: Commit and release first session
    A-->>C: start
    A->>G: Request streamed completion
    loop Non-empty text
        G-->>A: Provider chunk
        A-->>C: delta
    end
    alt Normal stop and valid reply
        A->>D: New session, recheck open state, insert one assistant row
        D-->>A: Commit succeeds
        A-->>C: done
    else Failure or disconnect
        A->>G: Close upstream stream
        A-->>C: error if still connected
    end
```

- The [route](../app/api/chat.py) reuses Phase 6 input validation and `prepare_turn`. The function-scoped dependency releases its session before streaming. The response keeps plain context data and a session factory.
- The [Groq adapter](../app/llm/groq.py) uses `stream=True` and `async for`. It accepts usage metadata separately from text, rejects truncation and requires a normal stop reason. The provider contract requires an exception on premature termination.
- The [streaming service](../app/services/streaming.py) accumulates the reply in memory. JSON encoding escapes newlines in generated text, preventing a model from adding SSE fields. The booking filter checks accumulated text, including phrases split across chunks. It remains a heuristic and cannot retract earlier deltas.
- A second session opens only after generation succeeds. The shared `save_reply` function locks the conversation briefly and rejects a late reply if the conversation closed. Committing once avoids one INSERT per token and prevents partial drafts becoming ordinary history.

## REST, SSE and WebSockets

REST describes how HTTP resources are organized. An endpoint can use those same conventions and stream SSE as its response format.

| Approach | Direction | Good fit |
| --- | --- | --- |
| HTTP with one JSON response | Request followed by one result | Short operations or a complete reply |
| HTTP with SSE | One request followed by a sequence of server events | Incremental text with a clear end |
| WebSocket | Either side can send messages over the open connection | Continuous two-way interaction |

### TypeScript fetch and Python iteration

Browser `EventSource` uses GET. This endpoint accepts POST with a JSON body, so a TypeScript client would use `fetch`. The following is a reading example for this server's single-line JSON frames.

```typescript
const controller = new AbortController()
const response = await fetch(url, {
  method: "POST",
  headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
  body: JSON.stringify({ content: "Hello" }),
  signal: controller.signal,
})
if (!response.ok || !response.body) throw new Error(String(response.status))
const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
let pending = ""
while (true) {
  const { value, done } = await reader.read()
  if (done) break
  pending += value
  let boundary
  while ((boundary = pending.indexOf("\n\n")) >= 0) {
    const frame = pending.slice(0, boundary)
    pending = pending.slice(boundary + 2)
    const [event, data] = frame.split("\n")
    console.log(event.slice(7), JSON.parse(data.slice(6)))
  }
}
```

An HTTP read may contain half an event or several events. Keep incomplete text until a blank line arrives. The decoder handles UTF-8 characters split across network reads. Python's `async for` over the Groq SDK already receives parsed provider chunks. A browser can call `controller.abort()` to cancel a fetch.

## Timing, buffering and cancellation

**Time to first text (TTFT)** is measured from the start of provider iteration to the first non-empty text chunk. Role-only and usage-only chunks do not count. A chunk can contain part of a token's rendered text or multiple tokens. Token usage comes from the provider.

**Generation latency** ends after the upstream stream finishes. Both metrics use a monotonic clock and milliseconds. They exclude initial database work and final persistence. Slow downstream writes can delay the next provider read and increase measured generation time. Client-perceived latency also includes networking and rendering.

The service uses the existing 30-second generation budget. The response asks intermediaries to avoid buffering and transformation. Proxies can ignore those headers. Measure actual client arrival times before deploying behind a proxy.

The response watches for disconnects concurrently with sending. If the client leaves, it cancels the sender, including while the model is silent. Closing the generator with `aclosing` releases the upstream SDK stream and HTTP client. Cancellation propagates without creating a fallback assistant message. Provider-side billing can still include work already performed.

## Production considerations and limitations

- Keep the service local. The existing development and loopback restrictions apply. There is no user authentication or conversation ownership check.
- Two concurrent requests can read different context and finish out of order. The row lock protects the final write without serializing entire turns. Send one turn at a time.
- A disconnect after commit can hide `done` from the client. Check history before resending. Requests have no idempotency key or event replay support.
- The configured completion cap bounds normal Groq output. Large numbers of concurrent streams still require memory, open sockets and monitoring. Avoid logging message bodies or credentials.

## Automated verification

```powershell
uv run --locked pytest -q
uv run --locked --with pgserver python -m pytest scripts/test_conversations_postgres.py -q
```

The offline tests use fake streams, intercepted SDK responses and direct ASGI events for cancellation. The integration test starts disposable PostgreSQL and checks history before and after generation. Neither command calls a live model.

## Interview questions

**Why use an async generator?** It yields text as it arrives and allows other tasks to run between reads.

**Why can HTTP 200 be followed by an error?** The status travels in the initial headers. A later provider or database failure must be represented in the response body.

**Why does done wait for commit?** Clients use it to identify a durable assistant row. A provider's stop signal alone says nothing about PostgreSQL.

**Why close the upstream stream when the browser leaves?** It releases network resources and avoids continuing to consume unwanted output.

**Why can a low server TTFT still feel slow?** A proxy or client can buffer several chunks before showing the first one.

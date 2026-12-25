# Phase 8C — Streaming TableTalk tools

POST a JSON message such as `{"content":"Please prepare a table for two on January 5, 2030 at 11 AM."}` to `/api/v1/conversations/{conversation_id}/chat/stream` with a configured TableTalk conversation. The response uses text/event-stream. The existing local development restrictions apply.

```mermaid
flowchart LR
    API -->|save user message| DB[(PostgreSQL)]
    API --> Loop
    Loop -->|stream a round| Groq
    Groq -->|indexed function fragments| Loop
    Loop -->|validate batch| Dispatcher
    Dispatcher -->|scoped transaction| DB
    Dispatcher -->|result| Loop
    Loop -->|verified text| SSE
    SSE -->|save assistant once| DB
```

## Reading events

Each frame ends with a blank line. Read the event name and parse its data as JSON. An illustrative preparation emits these frames (IDs and timings are placeholders).

```text
event: start
data: {"conversation_id":"<conversation UUID>"}

event: tool_start
data: {"tool":"prepare_reservation"}

event: tool_end
data: {"tool":"prepare_reservation","ok":true}

event: delta
data: {"text":"Reservation <backend UUID> is pending; explicit confirmation is required."}

event: done
data: {"message_id":"<message UUID>","ttft_ms":10938,"generation_ms":10938,"usage":null}

```

Tool events carry an allowlisted name and an outcome. Arguments, provider call IDs and raw results stay on the server. A domain rejection can produce a failed tool_end followed by a truthful assistant reply. A timeout emits an error with code `timeout`; provider and persistence failures use the existing stream error codes. A disconnected client may receive no terminal frame.

## Execution and cancellation

Groq can split JSON inside a string or interleave calls. Each request has a fresh buffer keyed by call index. The provider requires a terminal tool_calls finish reason, and the loop checks IDs, permissions and schemas before dispatching the batch. The existing loop executes up to six calls across five rounds and can finish early with a receipt. TableTalk text is buffered until the backend can render verified facts. Ordinary agents retain incremental text deltas. Confirmation and cancellation still require explicit API actions.

```mermaid
flowchart TD
    Disconnect --> Cancel[Cancel response task]
    Cancel --> Close[Close upstream stream and tool session]
    Close --> History[Reload conversation and reservation history]
    Commit[Write already committed] --> History
```

The 30-second generation budget spans rounds and tools. Tool budgets still apply within it. Cancellation unwinds the current await. A pending write can commit before disconnection, and the assistant save can race with disconnection near completion. Inspect saved history before taking another action. The server never automatically replays an ambiguous write. Concurrent turns still lack serialization.

## Verification and interview questions

A live Groq and Neon request produced two start/end tool pairs, one grounded delta and done. Server TTFT and generation latency were both 10.938 seconds. The in-process HTTP request took 18.74 seconds including turn preparation and persistence. PostgreSQL contained one pending reservation and one assistant reply whose text exactly matched the streamed delta and referenced that row. The synthetic records were removed. This single sample measures server behavior, not a browser latency distribution.

- **Why wait for a finish reason?** A syntactically valid JSON prefix can be followed by more fragments, and a dropped connection does not authorize execution.
- **Why can tool progress arrive long before TTFT?** TTFT measures the first customer-facing text. Tool events report work while the server verifies the answer.
- **What does done guarantee?** The completed assistant message was saved. A successful tool_end alone only describes that tool operation.

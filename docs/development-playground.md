# VoiceForge development playground

## Try a conversation

1. Use the migrated development database and the [existing Groq configuration](phase06-llm-integration.md). Keep `ENVIRONMENT=development`. API keys belong in the server's local environment. The browser never needs them.
2. From the repository root run `uv sync --locked` and `uv run uvicorn app.main:app --host 127.0.0.1 --reload`.
3. Open [the playground](http://127.0.0.1:8000/playground). On a narrow screen use the top-left button to open the sidebar.
4. Select an agent or choose **Create agent**, enter a name and system prompt, then save. Use the pencil to edit the selected agent. Inactive agents and closed conversations are read-only in chat.
5. Choose **New conversation**. Type a message and press Enter. Shift+Enter adds a newline. With **Streaming** on, watch the draft grow. Try **Stop generation** during a long response.
6. Turn streaming off and send another message. The complete reply appears at once. Select a previous conversation, then reload the tab. The browser restores the selection and fetches saved messages again.

Manual requests use your configured backend, persist development data and may consume Groq quota. Use synthetic data. Keep this unauthenticated page off public networks and reverse proxies. A local proxy could make a remote request appear local.

## Files and responsibilities

| File | Responsibility |
| --- | --- |
| [app/api/playground.py](../app/api/playground.py) | Serves the page and three allowlisted assets using FastAPI FileResponse |
| [index.html](../app/playground/index.html) | Sidebar, agent dialog, transcript, composer and metrics |
| [style.css](../app/playground/style.css) | Layout, focus states and a collapsible mobile sidebar |
| [app.js](../app/playground/app.js) | Fetch calls, selection state, controls and rendering |
| [stream.js](../app/playground/stream.js) | Turns arbitrary response bytes into complete VoiceForge events |

FastAPI registers the page and assets only in development. Each route runs the same loopback check as the business APIs. The files are static and the content security policy restricts browser requests to this origin. Agent prompts are editable data visible to local users, so do not put secrets in them.

## Fetch and state

The browser sends HTTP requests to the same server that supplied the HTML. A URL starting with `/` uses the current host and port. This example lists agents.

```js
const response = await fetch("/api/v1/agents?limit=20&offset=0");
if (!response.ok) throw new Error("Could not load agents");
const agents = await response.json();
```

Fetch resolves even when an endpoint returns an HTTP error like 409. Check `response.ok` before processing the body. Network failures reject the promise. The playground displays failures and re-enables the controls when the request ends.

The agent editor sends POST for a new agent and PATCH for edits. Conversation creation sends the selected agent ID and the chat channel. The sidebar requests conversations filtered by agent. Since there are no conversation titles, each entry uses a channel, short ID and creation time.

The page stores only the last agent ID, conversation ID and streaming preference in local storage. PostgreSQL remains the source of truth. The page reads lists in batches of 100 until a short page arrives. This is convenient for small development histories. Very long histories can take time and memory. Other tabs can change the data, so use the refresh button to reload it.

## One message, one POST

```mermaid
flowchart TD
    A[Send content] --> B{Streaming enabled?}
    B -->|No| C[POST chat]
    C --> D[Read JSON message and usage]
    B -->|Yes| E[POST chat/stream]
    E --> F[Decode and parse SSE frames]
    F --> G[Append delta text to draft]
    G --> H[Done confirms persistence]
    F --> I[Stop, error or incomplete stream]
    I --> J[Reload saved history]
```

Both chat endpoints already save the user message. A separate POST to the messages endpoint would duplicate it. The browser only handles interaction. Conversation validation, role assignment, context preparation, generation and database commits stay on the server.

## ReadableStream and SSE

A JSON response can be consumed with `response.json()`. A streaming response provides a `ReadableStream` through `response.body`. Its reader yields bytes as they become available.

```js
const reader = response.body.getReader();
const decoder = new TextDecoder();
while (true) {
  const { value, done } = await reader.read();
  if (done) break;
  console.log(decoder.decode(value, { stream: true }));
}
console.log(decoder.decode());
reader.releaseLock();
```

A network read can end halfway through an emoji or contain several events. The streaming decoder keeps incomplete UTF-8 bytes between reads. The parser then keeps incomplete text between reads. For example, these two reads together contain one event.

```js
const first = 'event: delta\ndata: {"te';
const second = 'xt":"Hello"}\n\n';
```

The parser finds a blank line, accepts LF and CRLF endings, joins data lines and parses the JSON only once the event is complete. Any remaining text stays in the buffer. Its async generator yields one event at a time to a `for await...of` loop. The built-in EventSource interface uses GET. Fetch lets this page send a JSON POST body and consume the resulting stream.

- **start** indicates that the backend saved the input.
- **delta** adds plain text to the provisional assistant reply. DOM `textContent` and `append(string)` show angle brackets literally, even when the output looks like HTML.
- **done** confirms that the backend saved the complete reply. A successful HTTP status alone cannot confirm this.
- **error** reports a failure after streaming began. A closed connection without a terminal event is also treated as incomplete.

## Stopping and measuring a reply

```js
const controller = new AbortController();
const response = await fetch(url, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ content: "Hello" }),
  signal: controller.signal,
});
// The Stop button calls this while the request or its body is still active.
controller.abort();
```

Each streaming request gets a fresh controller. Aborting interrupts the browser read and lets FastAPI detect the disconnect. A user message may already be committed. If the last commit raced with cancellation, the assistant reply can also be present. The page reloads history after interruption. Refresh before resending if the outcome is unclear. The non-streaming endpoint has no Stop control.

TTFT is the server's time to first nonempty text chunk and is available on a completed stream. Latency measures elapsed browser time from send to the complete JSON result or SSE done event, including network and persistence. Tokens shows the provider's total when supplied. Hover the count for prompt and completion counts. A dash means unavailable. Metrics describe the latest request in this tab and are not stored with messages.

## Automated checks

Run `uv run --locked pytest -q` for the normal suite. The optional browser test uses installed Chrome and temporary Python tooling through uv. No Node installation, npm packages or frontend build step are required.

```powershell
uv run --locked --with pgserver --with playwright python -m pytest scripts/test_playground_browser.py -q
```

The browser test starts FastAPI on loopback with disposable PostgreSQL and a fake chat provider. It exercises agent editing, history restoration, both reply modes, cancellation, errors, safe text rendering, mobile navigation and a stream split into individual bytes.

## Restaurant reservations

The reservation panel belongs to the selected conversation. Open it, choose a party size from 1 to 8, a date, and a start time in **Asia/Kolkata**. Monday is closed. Other days offer 90-minute slots that fit within the restaurant's published hours. The browser sends an offset-aware timestamp such as `2030-01-05T11:00:00+05:30`; the server validates the slot again and stores its UTC equivalent.

1. Select the configured TableTalk agent and start a conversation. The server returns a 404 for reservation history under other agents, which the panel explains without interrupting chat.
2. Select a future slot and choose **Check availability**. This only reports current availability and does not hold a table.
3. Choose **Prepare reservation**. The new row appears as **Pending** and does not yet claim a table.
4. Choose **Confirm booking** on that row. The request sends `{ "confirm": true }`; the server chooses a free table and the row becomes **Confirmed**.
5. Choose **Cancel reservation** to release the table. The row becomes **Cancelled**. Reload the page to see the saved status again.

The form also shows a clear message when no suitable table is free or a different party size already occupies this conversation's slot. Server responses remain authoritative because availability can change between checking and confirming. Confirmation can return a conflict after an earlier availability check if another request books the last table. The panel reloads reservation history after every operation. Booking and cancellation require the user's button action. LLM tools can only check or prepare reservations.

The browser creates text nodes for status and details, so API data is never injected as raw HTML. No credentials are sent to the browser. The schedule is mirrored in the form for convenient choices, while the backend owns the actual validation and booking rules. If restaurant hours change, update both the server schedule and these options. Reservation history is scoped to the selected conversation.

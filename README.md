# VoiceForge AI

VoiceForge AI aims to support text chat, browser voice and phone calls with shared conversation memory, tool calling and configurable business integrations. Restaurant reservations are the first planned use case.

**Phase 2 covers database connectivity.** With a Neon URL in `DATABASE_URL`, run `uv run python -m scripts.test_database` to check PostgreSQL access. The API's health endpoint remains independent of PostgreSQL. See the [database guide](docs/phase02-database.md) for the connection workflow and TLS settings.

## Run locally

<<<<<<< HEAD
Open the [development playground](http://127.0.0.1:8000/playground) after starting FastAPI to manage agents, switch conversations and test chat in either response mode. See the [playground guide](docs/development-playground.md) for setup, browser tests and cancellation behavior.
=======
The optional [Phase 8A TableTalk guide](docs/phase08a-tool-calling.md) shows how to give one development agent access to fictional restaurant hours and details through non-streaming chat. Tools are off by default.
>>>>>>> main

See the [Phase 8B reservation guide](docs/phase08b-reservations.md) for the migration, fictional table inventory and conversation-scoped booking API. TableTalk can prepare a request. Only explicit API actions can confirm or cancel it.

For local text chat, see the [Phase 6 Groq setup and Swagger walkthrough](docs/phase06-llm-integration.md). Chat needs a migrated development database, an active agent, an open conversation and both Groq settings.

To watch a reply arrive in chunks, follow the [Phase 7 SSE guide and PowerShell example](docs/phase07-streaming.md). Use either chat endpoint once per user message.

See the [Phase 3 model and migration guide](docs/phase03-database-models.md) for the schema, database target checks and migration workflow.

Install uv and run these commands in the repository root. uv uses the Python 3.11 pin and creates a local virtual environment.

```powershell
uv sync --locked
uv run pytest -q
uv run uvicorn app.main:app --reload
```

Defaults work without a configuration file. To customize them, copy `.env.example` to `.env` if you have no local file, edit it and restart the server. Keep debug mode off in production. Use reload only during development.

Open [Swagger UI](http://127.0.0.1:8000/docs) or check [GET /health](http://127.0.0.1:8000/health) from a second PowerShell terminal.

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
```

The default HTTP 200 response contains the following JSON.

```json
{"status":"healthy","service":"voiceforge-ai","version":"0.1.0"}
```

Stop the server with Ctrl+C. See the [Phase 1 guide](docs/phase01-foundation.md) for the request flow, configuration and interview practice.

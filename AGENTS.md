# MRKTPLCE

Agent Orchestration / MCP Marketplace platform. Admin platform manages MCP servers, tools, providers, client credentials, and 3rd-party APIs; a client gateway serves authenticated client apps against that catalog.

## Stack

- **Backends**: Python 3.12 / FastAPI / SQLAlchemy 2 async / SQLite (aiosqlite). Managed with `uv` (see `pyproject.toml`, `uv.lock`).
- **Frontends**: Svelte 5 + Vite + Tailwind CSS 4, served by nginx in Docker.
- **Orchestration**: Docker Compose (all 6 services). Makefile: `make up`, `make down`, `make logs`, `make logs-backend`, `make logs-frontend`, `make logs-all`.
- **MCP**: Python `mcp` SDK >=1.2 for running MCP servers.

## Architecture (6 services in docker-compose.yml)

| Port | Service | Purpose |
|------|---------|---------|
| 5173 | `admin_frontend` | Svelte admin UI |
| 8000 | `admin_backend` | FastAPI admin API (auth, users, tools, MCPs, 3rd-party APIs, credentials, providers, dashboard) |
| 5174 | `client_frontend` | Svelte client UI |
| 8001 | `client_backend` | FastAPI client gateway (credential-verified, per-client MCP access) |
| 8080 | `whatsapp_bridge` | Go bridge for WhatsApp QR linking (shares `./mcp-servers/whatsapp-mcp/whatsapp-bridge`) |
| — | `startup_banner` | Prints URLs, exits |

## Layout

- `backend/admin/` — admin FastAPI app. `app/core/` config/crypto/database/security, `app/models/` (User, Tool, MCPServer, ThirdPartyAPI, ClientCredential, ProviderConnection, ClientMCPAccess), `app/api/v1/` routers, `app/services/` (mcp_runtime, provider_config, provider_auth, provider_executor, chat, client_mcp_access, provider_config). Known-good provider configs (gmail, whatsapp, notion, quickbooks, api_key_example) live in `tests/fixtures/presets/*.json` as test fixture data.
- `backend/client/` — client gateway FastAPI app. Adds `/api/v1/client/*` endpoints and `app/services/chat_tasks.py`. Imports admin code via `sys.path` injection (admin's `app` package is shared). `chat_tasks` is loaded via `importlib` to avoid a name clash with admin's `app.services`.
- `frontend/admin/` & `frontend/client/` — Svelte 5 apps; admin UI has components: UserManagement, ThirdPartyAPIs, ToolRegistry, MCPServers, ClientCredentials, Dashboard, Modal.
- `mcp-servers/` — bundled MCP servers: `quickbooks-online-mcp-server` (TypeScript), `whatsapp-mcp` (uses the Go bridge).
- `main.py` — stub entrypoint (`Hello from mrktplc!`), not part of the real stack.

## Key concepts

- **MCP transport types**: `stdio`, `sse`, and `PLATFORM_INTERNAL` (generic provider-driven MCP — config from `MCPServer.config`, executed via `provider_executor` with OAuth2 tokens from `ProviderConnection`).
- **Provider connections**: OAuth2 tokens encrypted (Fernet) and stored per client credential + MCP server. `provider_auth` handles auth flow, token refresh, and reconnect-required errors.
- **Client auth**: every client endpoint verifies a client credential via `verify_client_credential`; per-client MCP enable/disable is stored in `ClientMCPAccess`.
- **Chat**: `/api/v1/client/chat` submits an async `nlp_chat` task (returns `task_id`), polled via `/api/v1/client/chat/{task_id}`.
- **LLM**: OpenAI-compatible chat completions. `LLM_PROVIDER` selects a preset (gemini default, openai, openrouter, groq, ollama, azure, custom); base URL/model auto-filled from preset when empty; provider-specific keys auto-picked (`GEMINI_API_KEY`, etc.).

## Config / env

- Root `.env` read by backends (path resolved from `backend/admin/app/core/config.py`, project root 4 levels up). See `.env.example`.
- Key vars: `SECRET_KEY`, `DATABASE_URL_ADMIN`/`DATABASE_URL_CLIENT`, `ENCRYPTION_KEY` (Fernet; derived from SECRET_KEY if empty), `CORS_ORIGINS` (JSON array), `PROVIDER_OAUTH_REDIRECT_URI`, `LLM_*`, and provider API keys.
- Default admin DB: `sqlite+aiosqlite:///./data/agent_admin.db` (shared by both backends — client uses `../admin/data/agent_admin.db`).

## Running

- `make up` (docker compose up -d --build), `make down`, `make logs` / `make logs-backend` / `make logs-frontend` / `make logs-all`.
- Admin API docs: `http://localhost:8000/docs`; client API docs: `http://localhost:8001/docs`.
- Seed data runs on admin backend startup (`seed_initial_data`).

## Tests

- `backend/admin/tests/` — pytest (asyncio). Covers auth, crypto, provider auth/OAuth flow, provider executor, stdio OAuth seeding, and a real client-gateway test (`test_client_gateway_real.py`).
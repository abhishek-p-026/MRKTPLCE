# MRKTPLCE — API Reference

Two FastAPI services expose versioned REST APIs under `/api/v1`.

- **Admin API** — `http://localhost:8000` — `OpenAPI: /docs`, `OpenAPI JSON: /api/v1/openapi.json`
- **Client Gateway API** — `http://localhost:8001` — `OpenAPI: /docs`

> The `admin_backend` also exposes the `/api/v1/client/*` gateway routes (shared router). The client UI and the OAuth redirect target `:8001`.

## Authentication

### Admin (JWT Bearer)
```
POST /api/v1/auth/login
Authorization: Bearer <access_token>   (for all protected endpoints)
```

### Client (API Key header)
```
X-Client-Key: mrktplc_ck_<32-hex>
```
Issued by admins via `POST /api/v1/credentials` (raw key returned **once**).

### Common error shape
FastAPI errors return `application/json`:
```json
{ "detail": "Human readable message" }
```

---

# 1. Admin API (port 8000)

## 1.1 Authentication

### POST `/api/v1/auth/login`
Authenticate and receive a JWT (24 h expiry).

**Request body**
```json
{
  "email": "admin@mrktplc.com",
  "password": "Admin@123456"
}
```

**Response `200 OK`**
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer",
  "user": {
    "email": "admin@mrktplc.com",
    "full_name": "Super Admin",
    "role": "admin",
    "is_active": true,
    "id": 1,
    "created_at": "2026-08-20T10:00:00Z",
    "updated_at": "2026-08-20T10:00:00Z"
  }
}
```

| Code | Body |
|------|------|
| 401 | `{"detail": "Incorrect email or password"}` |
| 400 | `{"detail": "User account is deactivated"}` |

### GET `/api/v1/auth/me`
**Auth:** Bearer. Returns the current user.

**Response `200 OK`** — `UserResponse` (see fields above, minus `access_token`).

---

## 1.2 Users  (requires admin role)

`UserRole`: `admin` | `developer` | `user`

### GET `/api/v1/users`
**Response `200 OK`**
```json
[
  {
    "id": 1,
    "email": "admin@mrktplc.com",
    "full_name": "Super Admin",
    "role": "admin",
    "is_active": true,
    "created_at": "2026-08-20T10:00:00Z",
    "updated_at": "2026-08-20T10:00:00Z"
  }
]
```

### POST `/api/v1/users`
**Request body**
```json
{
  "email": "dev2@mrktplc.com",
  "full_name": "Dev Two",
  "role": "developer",
  "is_active": true,
  "password": "Secret@123"
}
```

**Response `201 Created`** — `UserResponse`. **400** `{"detail": "Email already registered"}`.

### PUT `/api/v1/users/{user_id}`
**Request body** (all fields optional; partial update)
```json
{ "full_name": "Renamed", "is_active": false }
```
**Response `200 OK`** — `UserResponse`. **404** `{"detail": "User not found"}`. **400** `{"detail": "Email already in use"}`.

### DELETE `/api/v1/users/{user_id}`
**Response `204 No Content`.** **404** not found. **400** `{"detail": "Cannot delete current logged in admin user"}`.

---

## 1.3 Open Source Tools

`execution_type`: `python_script` | `builtin_function` | `docker_container`
`status`: `active` | `deprecated` | `maintenance`

### GET `/api/v1/tools`
**Response `200 OK`**
```json
[
  {
    "id": 1,
    "name": "Web Scraper",
    "slug": "web-scraper",
    "description": "Extracts page content",
    "category": "General",
    "execution_type": "python_script",
    "code_snippet": null,
    "parameters_schema": { "type": "object", "properties": { "url": { "type": "string" } } },
    "status": "active",
    "is_official": true,
    "created_at": "2026-08-20T10:00:00Z",
    "updated_at": "2026-08-20T10:00:00Z"
  }
]
```

### POST `/api/v1/tools`
**Request body**
```json
{
  "name": "Web Scraper",
  "slug": "web-scraper",
  "description": "Extracts page content",
  "category": "General",
  "execution_type": "python_script",
  "code_snippet": null,
  "parameters_schema": { "type": "object", "properties": { "url": { "type": "string" } } },
  "status": "active",
  "is_official": true
}
```
**Response `201 Created`** — `ToolResponse`. **400** `{"detail": "Tool slug 'x' already exists"}`.

### GET / PUT / DELETE `/api/v1/tools/{tool_id}`
- GET → `200` `ToolResponse`; PUT → partial update, `200`; DELETE → `204`. **404** `{"detail": "Tool not found"}`.

### POST `/api/v1/tools/{tool_id}/test`
Simulated execution (no real execution engine).

**Request body**
```json
{ "params": { "url": "https://example.com" } }
```

**Response `200 OK`**
```json
{
  "status": "success",
  "tool_id": 1,
  "tool_slug": "web-scraper",
  "execution_type": "python_script",
  "input_parameters": { "url": "https://example.com" },
  "output": "Executed tool Web Scraper successfully with parameters: {'url': 'https://example.com'}"
}
```

---

## 1.4 MCP Servers

`transport_type`: `stdio` | `sse` | `websocket` (streamable HTTP) | `platform_internal`
`status`: `active` | `inactive` | `error`

### GET `/api/v1/mcps`
**Response `200 OK`**
```json
[
  {
    "id": 1,
    "name": "QuickBooks Online",
    "description": "QBO accounting via stdio MCP",
    "transport_type": "stdio",
    "server_url_or_cmd": "npx -y @mrktplc/quickbooks-mcp",
    "provider": "quickbooks",
    "base_url": null,
    "config": {},
    "env_vars": { "QUICKBOOKS_CLIENT_ID": "${QB_CLIENT_ID}" },
    "capabilities": { "tools": [ { "name": "get_customer", "description": "...", "input_schema": {} } ], "prompts": [], "resources": [] },
    "status": "active",
    "created_at": "2026-08-20T10:00:00Z",
    "updated_at": "2026-08-20T10:00:00Z"
  }
]
```

### POST `/api/v1/mcps`
**Request body**
```json
{
  "name": "QuickBooks Online",
  "description": "QBO accounting via stdio MCP",
  "transport_type": "stdio",
  "server_url_or_cmd": "npx -y @mrktplc/quickbooks-mcp",
  "provider": "quickbooks",
  "base_url": null,
  "config": {},
  "env_vars": {},
  "capabilities": {},
  "status": "active"
}
```
**Response `201 Created`** — `MCPResponse`. **400** `{"detail": "MCP server with name 'x' already exists"}`.

For `platform_internal` servers, `config` holds the full provider contract:
```json
{
  "provider": "gmail",
  "auth_scheme": "oauth2_auth_code",
  "auth": { "authorize_url": "https://accounts.google.com/o/oauth2/v2/auth", "token_url": "https://oauth2.googleapis.com/token", "scope": "..." },
  "credentials_fields": [ { "name": "client_id", "secret": false }, { "name": "client_secret", "secret": true } ],
  "environments": [ { "name": "default", "base_url": "https://gmail.googleapis.com/gmail/v1/users/me" } ],
  "tools": [ { "name": "list_messages", "description": "...", "input_schema": { "type": "object", "properties": {} }, "http": { "method": "GET", "path": "/messages" } } ]
}
```

### GET / PUT / DELETE `/api/v1/mcps/{mcp_id}`
- GET → `200` `MCPResponse`; PUT → partial update `200`; DELETE → `204`. **404** `{"detail": "MCP server not found"}`.

### POST `/api/v1/mcps/{mcp_id}/ping`
**No body.** Checks reachability / validates config.

**Response `200 OK`**
```json
{
  "mcp_id": 1,
  "status": "healthy",
  "latency_ms": 48.7,
  "capabilities_discovered": { "tools": ["get_customer", "search_invoices"] }
}
```
| Code | Detail |
|------|--------|
| 400 | `MCP runtime error: <stderr tail>` |
| 200 | `status: "error"` inside body if connection failed |

### POST `/api/v1/mcps/discover`
Discover capabilities from an existing server **or** an ad-hoc (unsaved) one.

**Request body — existing server**
```json
{ "mcp_id": 1 }
```
**Request body — ad-hoc**
```json
{ "server_url_or_cmd": "npx -y @modelcontextprotocol/server-memory", "transport_type": "stdio", "env_vars": {} }
```

**Response `200 OK`**
```json
{
  "status": "discovered",
  "transport_type": "stdio",
  "capabilities": {
    "tools": [ { "name": "store", "description": "...", "input_schema": { "type": "object", "properties": {} } } ],
    "prompts": [],
    "resources": []
  }
}
```
Discovered tools are cached onto the stored `MCPServer.capabilities`.

---

## 1.5 Third-Party APIs

`auth_type`: `bearer` | `header_api_key` | `query_param` | `none`
`status`: `active` | `disabled` | `deprecated`

### GET `/api/v1/third-party-apis`
**Response `200 OK`**
```json
[
  {
    "id": 1,
    "service_name": "OpenAI",
    "slug": "openai",
    "provider": "OpenAI",
    "base_url": "https://api.openai.com/v1",
    "auth_type": "bearer",
    "auth_header_key": "Authorization",
    "api_key_masked": "sk-proj-****8f92",
    "rate_limit_rpm": 60,
    "custom_headers": {},
    "endpoints_schema": {},
    "status": "active",
    "created_at": "2026-08-20T10:00:00Z",
    "updated_at": "2026-08-20T10:00:00Z"
  }
]
```

### POST `/api/v1/third-party-apis`
**Request body**
```json
{
  "service_name": "OpenAI",
  "slug": "openai",
  "provider": "OpenAI",
  "base_url": "https://api.openai.com/v1",
  "auth_type": "bearer",
  "auth_header_key": "Authorization",
  "api_key": "sk-proj-abcdef...",
  "rate_limit_rpm": 60,
  "custom_headers": {},
  "endpoints_schema": {},
  "status": "active"
}
```
**Response `201 Created`** — `ThirdPartyAPIResponse` (key stored Fernet-encrypted; only `api_key_masked` returned). **400** `{"detail": "API slug 'x' already exists"}`.

### GET / PUT / DELETE `/api/v1/third-party-apis/{api_id}`
- GET → `200`; PUT → partial update (include `api_key` to rotate), `200`; DELETE → `204`. **404** `{"detail": "Third Party API not found"}`.

### POST `/api/v1/third-party-apis/{api_id}/test`
**Request body**
```json
{ "endpoint_path": "/models", "method": "GET", "payload": {} }
```
**Response `200 OK`** (simulated)
```json
{
  "status": "success",
  "api_id": 1,
  "provider": "OpenAI",
  "endpoint_tested": "https://api.openai.com/v1/models",
  "auth_header": "Authorization: sk-proj-****8f92",
  "response": { "message": "API Connection test successful", "status_code": 200 }
}
```

---

## 1.6 Dashboard

### GET `/api/v1/dashboard/stats`
**Response `200 OK`**
```json
{
  "users": { "total": 2 },
  "tools": { "total": 5 },
  "mcp_servers": { "total": 4 },
  "third_party_apis": { "total": 3 },
  "client_credentials": { "total": 2 },
  "system_status": "operational"
}
```

---

## 1.7 Client Credentials

`scopes` default: `{"tools": ["*"], "mcps": ["*"], "services": ["*"]}`

### GET `/api/v1/credentials`
**Response `200 OK`**
```json
[
  {
    "id": 1,
    "client_name": "Acme App",
    "api_key_masked": "mrktplc_ck_abcdef12****8f92",
    "api_key_raw": null,
    "user_id": 1,
    "scopes": { "tools": ["*"], "mcps": ["*"], "services": ["*"] },
    "is_active": true,
    "created_at": "2026-08-20T10:00:00Z",
    "updated_at": "2026-08-20T10:00:00Z"
  }
]
```

### POST `/api/v1/credentials`
**Request body**
```json
{
  "client_name": "Acme App",
  "scopes": { "tools": ["*"], "mcps": ["*"], "services": ["*"] },
  "is_active": true
}
```
**Response `201 Created`** — `api_key_raw` is returned **only here** (once):
```json
{
  "id": 2,
  "client_name": "Acme App",
  "api_key_masked": "mrktplc_ck_abcdef12****8f92",
  "api_key_raw": "mrktplc_ck_9f1c2a3b4c5d6e7f8a9b0c1d2e3f4a5b",
  "user_id": 1,
  "scopes": { "tools": ["*"], "mcps": ["*"], "services": ["*"] },
  "is_active": true,
  "created_at": "2026-08-20T10:00:00Z",
  "updated_at": "2026-08-20T10:00:00Z"
}
```

### DELETE `/api/v1/credentials/{cred_id}`
**Response `204 No Content`.** **404** `{"detail": "Client credential not found"}`.

---

# 2. Client Gateway API (port 8001)

All endpoints require header `X-Client-Key: mrktplc_ck_...`. An invalid/missing key returns `401 {"detail": "Invalid or revoked Client API Key"}` / `401 {"detail": "Missing required header 'X-Client-Key'"}`.

## 2.1 Authentication

### POST `/api/v1/client/auth/verify`
**No body.**
**Response `200 OK`**
```json
{ "status": "valid", "client_name": "Acme App", "masked_key": "mrktplc_ck_abcdef12****8f92", "scopes": { "tools": ["*"], "mcps": ["*"], "services": ["*"] } }
```

## 2.2 Third-Party Services

### GET `/api/v1/client/services`
List active third-party services.
**Response `200 OK`**
```json
[
  {
    "id": 1,
    "service_name": "OpenAI",
    "slug": "openai",
    "provider": "OpenAI",
    "base_url": "https://api.openai.com/v1",
    "auth_type": "bearer",
    "rate_limit_rpm": 60,
    "status": "active"
  }
]
```

### POST `/api/v1/client/services/{slug}/call`
**Request body** — arbitrary JSON (passed through to the service proxy).
```json
{ "action": "query", "params": { "limit": 10 } }
```
**Response `200 OK`**
```json
{
  "status": "success",
  "client": "Acme App",
  "service": "OpenAI",
  "provider": "OpenAI",
  "request_payload": { "action": "query", "params": { "limit": 10 } },
  "response": { "message": "Proxied call to OpenAI at https://api.openai.com/v1", "result": "Successfully executed OpenAI request", "data": { "action": "query", "params": { "limit": 10 } } }
}
```
**404** `{"detail": "Service 'x' not found or inactive"}`.

## 2.3 Open Source Tools

### GET `/api/v1/client/tools`
**Response `200 OK`**
```json
[
  {
    "id": 1,
    "name": "Web Scraper",
    "slug": "web-scraper",
    "description": "Extracts page content",
    "category": "General",
    "execution_type": "python_script",
    "parameters_schema": { "type": "object", "properties": { "url": { "type": "string" } } },
    "status": "active"
  }
]
```

### POST `/api/v1/client/tools/{slug}/execute`
**Request body** — arbitrary JSON input.
```json
{ "url": "https://example.com" }
```
**Response `200 OK`**
```json
{
  "status": "success",
  "client": "Acme App",
  "tool_name": "Web Scraper",
  "execution_type": "python_script",
  "inputs": { "url": "https://example.com" },
  "output": "Successfully executed tool 'Web Scraper' (python_script) with payload: {'url': 'https://example.com'}"
}
```
**404** `{"detail": "Tool 'x' not found or inactive"}`.

## 2.4 MCP Integrations

### GET `/api/v1/client/mcps`
List active MCPs with live tool catalogs, per-client enablement, and provider-connection state.

**Response `200 OK`**
```json
[
  {
    "id": 1,
    "name": "Gmail (Google)",
    "description": "Read/send Gmail",
    "transport_type": "platform_internal",
    "provider": "gmail",
    "capabilities": { "tools": [ { "name": "list_messages", "description": "...", "input_schema": { "type": "object", "properties": {} } } ] },
    "status": "active",
    "enabled": true,
    "requires_credentials": true,
    "provider_connected": false
  }
]
```
- `requires_credentials` — true for `platform_internal` or any server with declared `credentials_fields` (incl. WhatsApp bridge).
- `provider_connected` — true when the client's `ProviderConnection` has valid credentials/tokens.

### POST `/api/v1/client/mcps/{mcp_id}/connect`
Re-enable an integration for this client. **No body.**
**Response `200 OK`** `{"status": "connected", "mcp_id": 1, "name": "Gmail (Google)"}`
**404** `{"detail": "MCP Server not found or inactive"}`

### POST `/api/v1/client/mcps/{mcp_id}/disconnect`
Disable the integration, revoke provider tokens, evict the spawned session, and remove per-client credential files.
**Response `200 OK`** `{"status": "disconnected", "mcp_id": 1, "name": "Gmail (Google)"}`

### POST `/api/v1/client/mcps/{mcp_id}/discover`
Run `tools/list` (or read the platform-internal catalog). Requires the integration to be enabled; requires provider connection when the server needs credentials.

**Response `200 OK`**
```json
{
  "status": "discovered",
  "transport_type": "stdio",
  "capabilities": {
    "tools": [ { "name": "get_customer", "description": "...", "input_schema": { "type": "object", "properties": {} } } ],
    "prompts": [],
    "resources": []
  }
}
```
**403** `{"detail": "MCP integration is disconnected for this client"}` · **401** `{"detail": "Provider not connected for this client"}` · **400/502** discovery failure.

### POST `/api/v1/client/mcps/{mcp_id}/call`
Execute a tool on an MCP (real runtime or platform-internal executor, with automatic token refresh).

**Request body**
```json
{
  "tool_name": "send_text",
  "params": { "to": "919876543210", "body": "Hello from MRKTPLC" }
}
```
**Response `200 OK`** — envelope wrapping the normalized MCP result:
```json
{
  "status": "success",
  "client": "Acme App",
  "mcp_server": "WhatsApp Cloud API",
  "transport_type": "platform_internal",
  "executed_tool": "send_text",
  "input_params": { "to": "919876543210", "body": "Hello from MRKTPLC" },
  "mcp_response": { "result": { "messages": [ { "id": "wamid.x" } ] }, "tool": "send_text", "status": 200 }
}
```
For external MCPs, `mcp_response` is `{"content": [{"type":"text","text":"..."}], "isError": false, "structured_content": null}`.
**403** integration disabled · **401** provider not connected · **400/502** execution failure.

### GET `/api/v1/client/mcps/{mcp_id}/tools`
**Response `200 OK`**
```json
{ "tools": [ { "name": "get_customer", "description": "...", "input_schema": {} } ] }
```
**403** `{"detail": "MCP integration is disconnected for this client"}`.

## 2.5 WhatsApp Bridge (per-client QR linking)

### POST `/api/v1/client/mcps/{mcp_id}/whatsapp/link`
Start a QR link session for this client's own number.
**Response `200 OK`**
```json
{ "linked": false, "qr_ready": true }
```
**400** `{"detail": "This server does not use the WhatsApp bridge"}` · **502** bridge error.

### GET `/api/v1/client/mcps/{mcp_id}/whatsapp/qr`
Returns the QR code image.
**Response `200 OK`** — `image/png` body. **404** `{"detail": "QR not ready — start linking first"}`.

### GET `/api/v1/client/mcps/{mcp_id}/whatsapp/status`
**Response `200 OK`**
```json
{ "linked": true, "connected": true }
```

### POST `/api/v1/client/mcps/{mcp_id}/whatsapp/unlink`
**Response `200 OK`** `{"status": "unlinked"}`.

## 2.6 Provider Connections (platform-internal / credential-gated MCPs)

### GET `/api/v1/client/providers/{mcp_id}/config`
Public-safe provider config so the UI can render the connect form. No secrets.

**Response `200 OK`**
```json
{
  "provider": "gmail",
  "name": "Gmail (Google)",
  "auth_scheme": "oauth2_auth_code",
  "requires_redirect": true,
  "credentials_fields": [
    { "name": "client_id", "label": "Google OAuth Client ID", "type": "text", "secret": false, "options": null },
    { "name": "client_secret", "label": "Google OAuth Client Secret", "type": "password", "secret": true, "options": null }
  ],
  "environments": [ { "name": "default", "base_url": "https://gmail.googleapis.com/gmail/v1/users/me" } ],
  "default_environment": "default",
  "tools": [ { "name": "list_messages", "description": "...", "input_schema": { "type": "object", "properties": {} } } ]
}
```

### POST `/api/v1/client/providers/{mcp_id}/connect`
Store credentials; returns an OAuth2 authorization URL (redirect flow) or marks connected.

**Request body**
```json
{
  "credentials": { "client_id": "abc.apps.googleusercontent.com", "client_secret": "GOCSPX-..." },
  "environment": "default"
}
```

**Response `200 OK` — OAuth2 (redirect) provider**
```json
{ "authorization_url": "https://accounts.google.com/o/oauth2/v2/auth?client_id=...&state=...", "state": "ImE1Mj..." }
```
**Response `200 OK` — api_key / none provider**
```json
{ "connected": true }
```
**404** server not found/inactive · **400** invalid provider config.

### GET `/api/v1/client/providers/callback?code=...&state=...&realmId=...`
Browser callback from the provider (no `X-Client-Key`; identity via signed `state`).
**Response `200 OK`** — HTML that posts `{status:'connected'}` to the opener and closes.
Errors: **400** invalid/expired state · **502** token exchange failed.

### GET `/api/v1/client/providers/{mcp_id}/status`
**Response `200 OK`**
```json
{
  "connected": true,
  "environment": "default",
  "realm_id": "123456789",
  "token_expires_at": "2026-08-21T10:00:00Z",
  "refresh_token_expires_at": "2026-09-20T10:00:00Z"
}
```
Not connected → `{"connected": false, ...nulls}`.

### POST `/api/v1/client/providers/{mcp_id}/refresh`
Manually refresh OAuth tokens.
**Response `200 OK`**
```json
{ "status": "refreshed", "token_expires_at": "2026-08-21T10:00:00Z", "refresh_token_expires_at": "2026-09-20T10:00:00Z" }
```
**404** no connected account · **400** provider does not use token refresh · **401** reconnect required.

### POST `/api/v1/client/providers/{mcp_id}/disconnect`
Revoke tokens (best-effort), clear stored tokens, mark disconnected.
**Response `200 OK`**
```json
{ "status": "disconnected" }
```
(no connection → `{"status": "not_connected"}`)

## 2.7 NLP Chat

Chat runs as an async task (polled via `task_id`) **and** is durably persisted
on the data plane (`agent_client.db`, `chat_threads` / `chat_messages`) per
client credential — so conversation history survives restarts, unlike the
in-memory task registry (600 s TTL).

### POST `/api/v1/client/chat`
Submit an async chat task. Persists the user message and (later) the assistant
reply/error. Returns immediately with a `task_id` plus the resolved
`thread_id` (omit it to start a new conversation).

**Request body**
```json
{ "message": "Send a WhatsApp text to 919876543210 saying hello", "thread_id": "a1b2c3..." }
```
`thread_id` optional — when given it must belong to the calling client
(foreign ids → **404**); when omitted a new thread is created (title = first
user message).

**Response `202`-style (`200 OK`)**
```json
{ "task_id": "4f2a9c1e5b3d4f8a9b0c1d2e3f4a5b6c", "status": "queued", "thread_id": "a1b2c3..." }
```
**400** `{"detail": "message is required"}` · **401** invalid key · **404** `{"detail": "Thread not found or does not belong to this client"}`.

### GET `/api/v1/client/chat/{task_id}`
Poll the task until `status` is `done` or `error` (TTL 600 s). Owner-scoped — only the issuing client can read it.

**Response `200 OK` — done**
```json
{
  "task_id": "4f2a9c1e5b3d4f8a9b0c1d2e3f4a5b6c",
  "status": "done",
  "reply": "Sent your WhatsApp message to 919876543210.",
  "tool_calls": [
    { "mcp_id": 2, "mcp_name": "WhatsApp (Personal)", "tool_name": "send_text", "params": { "to": "919876543210", "body": "hello" } }
  ],
  "tool_results": [ "{\"result\":{\"success\":true,\"message\":\"Message sent\"},\"status\":200}" ],
  "tool_call": { "mcp_id": 2, "mcp_name": "WhatsApp (Personal)", "tool_name": "send_text", "params": { "to": "919876543210", "body": "hello" } },
  "tool_result": "{\"result\":{\"success\":true,\"message\":\"Message sent\"},\"status\":200}",
  "error": null
}
```
**Response `200 OK` — error**
```json
{
  "task_id": "...",
  "status": "error",
  "reply": null,
  "tool_calls": null,
  "tool_results": null,
  "tool_call": null,
  "tool_result": null,
  "error": "LLM_BASE_URL is not configured"
}
```
**404** `{"detail": "Chat task not found or expired"}`.

### GET `/api/v1/client/chat/threads`
List the calling client's saved conversations, newest-activity first.

**Response `200 OK`**
```json
[
  {
    "thread_id": "a1b2c3...",
    "title": "Send a WhatsApp text to 919876543210",
    "message_count": 2,
    "last_message": "Sent your WhatsApp message to 919876543210.",
    "created_at": "2026-08-21T10:00:00+00:00",
    "updated_at": "2026-08-21T10:00:05+00:00"
  }
]
```

### GET `/api/v1/client/chat/history?thread_id=<id>&limit=<n>`
Read back one thread's messages, oldest-first. Owner-scoped.

**Query params** — `thread_id` (required), `limit` (default `100`, max `500`).

**Response `200 OK`**
```json
[
  {
    "id": 1,
    "role": "user",
    "content": "Send a WhatsApp text to 919876543210 saying hello",
    "tool_calls": [],
    "tool_results": [],
    "created_at": "2026-08-21T10:00:00+00:00"
  },
  {
    "id": 2,
    "role": "assistant",
    "content": "Sent your WhatsApp message to 919876543210.",
    "tool_calls": [{ "mcp_id": 2, "mcp_name": "WhatsApp (Personal)", "tool_name": "send_text", "params": {} }],
    "tool_results": [ "{\"result\":{\"success\":true,\"message\":\"Message sent\"},\"status\":200}" ],
    "created_at": "2026-08-21T10:00:05+00:00"
  }
]
```
**404** `{"detail": "Thread not found or does not belong to this client"}`.

### DELETE `/api/v1/client/chat/history?thread_id=<id>`
Delete a thread and all its messages. Owner-scoped.

**Response `200 OK`**
```json
{ "status": "deleted", "thread_id": "a1b2c3..." }
```
**404** `{"detail": "Thread not found or does not belong to this client"}`.

---

# 3. Service Health

| Endpoint | Service | Response |
|----------|---------|----------|
| `GET /` | admin :8000 | `{"message": "...Admin Platform", "docs": "/docs", "api_v1": "/api/v1"}` |
| `GET /` | client :8001 | `{"message": "Agent Client Gateway API Service", "status": "operational", "docs": "/docs"}` |

---

# 4. Status Code Summary

| Code | Meaning / common use |
|------|----------------------|
| 200 | OK (incl. chat submit/poll, connect/disconnect) |
| 201 | Created (POST tools, mcps, users, third-party-apis, credentials) |
| 204 | No content (DELETE) |
| 400 | Validation / conflict / invalid config (`detail` explains) |
| 401 | Missing or invalid token / client key / provider not connected / reconnect required |
| 403 | Role restricted (admin-only) or MCP integration disabled for client |
| 404 | Resource not found / service inactive / task expired |
| 502 | Upstream failure (MCP discovery, bridge, OAuth token exchange) |
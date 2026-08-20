# API Reference

## Overview

The MRKTPLCE platform exposes two FastAPI backend web services:

1. **Admin Backend (`http://localhost:8000`)**: Administrative management for platform operators, database seeding, credentials management, and full MCP server CRUD.
2. **Client Gateway (`http://localhost:8001`)**: Multi-tenant, credential-verified API for client applications, chat integration, and isolated tool execution.

---

## Authentication Schemes

### 1. Admin API Authentication
- **Header**: `Authorization: Bearer <jwt_access_token>`
- **Obtaining Token**: `POST /api/v1/auth/login` (Form-encoded username & password).

### 2. Client Gateway Authentication
- **Header**: `X-API-Key: mrktplc_ck_<random_hex>` (or `Authorization: Bearer mrktplc_ck_<random_hex>`)
- Verifies key against `client_credentials` table in the control-plane database.

---

## Admin Backend API (`:8000`)

### Auth Endpoints

#### `POST /api/v1/auth/login`
Authenticate admin user and return JWT access token.
- **Request Body** (`application/x-www-form-urlencoded`):
  - `username` (string, required)
  - `password` (string, required)
- **Response `200 OK`**:
  ```json
  {
    "access_token": "eyJhbGciOiJIUzI1Ni...",
    "token_type": "bearer"
  }
  ```

#### `GET /api/v1/auth/me`
Get details of current authenticated admin user.

---

### MCP Server Management Endpoints

#### `GET /api/v1/mcps/`
List all registered MCP servers.
- **Query Parameters**:
  - `skip` (integer, default `0`)
  - `limit` (integer, default `100`)

#### `POST /api/v1/mcps/`
Register a new MCP server.
- **Request Body**:
  ```json
  {
    "name": "quickbooks-online",
    "description": "QuickBooks Online platform-internal MCP server",
    "transport_type": "platform_internal",
    "server_url_or_cmd": "",
    "provider": "quickbooks",
    "base_url": "https://sandbox-quickbooks.api.intuit.com",
    "config": { ... },
    "env_vars": {},
    "capabilities": { "tools": [...] },
    "status": "active"
  }
  ```

#### `GET /api/v1/mcps/{mcp_id}`
Retrieve details of a specific MCP server by ID.

#### `PUT /api/v1/mcps/{mcp_id}`
Update an existing MCP server configuration.

#### `DELETE /api/v1/mcps/{mcp_id}`
Remove an MCP server from the registry.

#### `POST /api/v1/mcps/load-preset/{preset_name}`
Load a pre-configured provider preset into the database (e.g. `quickbooks`, `gmail`, `notion`, `whatsapp`, `api_key_example`).

---

### Provider Connection Management Endpoints

#### `GET /api/v1/providers/`
List provider connection statuses.

#### `POST /api/v1/providers/{mcp_id}/connect`
Initiate connection / credential configuration for an MCP server.

#### `GET /api/v1/providers/oauth/{provider}/authorize`
Generate OAuth2 authorization URL for redirecting client users.

#### `GET /api/v1/providers/oauth/{provider}/callback`
OAuth2 redirect callback handler. Exchanges authorization code for tokens and saves encrypted connection.

---

### Client Credentials Management Endpoints

#### `GET /api/v1/client-credentials/`
List all client credentials.

#### `POST /api/v1/client-credentials/`
Create a new client credential API key.
- **Request Body**:
  ```json
  {
    "client_name": "Finance Analytics Portal",
    "scopes": { "tools": ["*"], "mcps": ["*"], "services": ["*"] }
  }
  ```
- **Response `201 Created`**:
  ```json
  {
    "id": 1,
    "client_name": "Finance Analytics Portal",
    "api_key_masked": "mrktplc_ck_****_9e4a",
    "api_key_raw": "mrktplc_ck_a1b2c3d4e5f67890a1b2c3d4e5f67890",
    "is_active": true,
    "created_at": "2026-08-20T21:00:00Z"
  }
  ```

---

## Client Gateway API (`:8001`)

All Client Gateway requests require the `X-API-Key: mrktplc_ck_...` header.

### MCP & Access Control Endpoints

#### `GET /api/v1/client/mcps`
List all MCP servers available to the calling client credential, along with per-client enablement state and provider connection status.
- **Headers**: `X-API-Key: mrktplc_ck_...`
- **Response `200 OK`**:
  ```json
  [
    {
      "id": 1,
      "name": "quickbooks-online",
      "description": "QuickBooks Online platform-internal MCP server",
      "transport_type": "platform_internal",
      "provider": "quickbooks",
      "status": "active",
      "enabled": true,
      "connection": {
        "is_connected": true,
        "realm_id": "9341452938471203",
        "connected_at": "2026-08-20T18:00:00Z"
      }
    }
  ]
  ```

#### `POST /api/v1/client/mcps/{mcp_id}/access`
Enable or disable an MCP server integration for the calling client credential.
- **Request Body**:
  ```json
  {
    "enabled": false
  }
  ```

#### `POST /api/v1/client/mcps/{mcp_id}/connect`
Connect / update credentials for a specific provider MCP server.

#### `POST /api/v1/client/mcps/{mcp_id}/disconnect`
Disconnect provider credentials for the calling client.

---

### Async Chat Gateway Endpoint

#### `POST /api/v1/client/chat`
Submit a natural language prompt to the AI agent. The agent dynamically selects enabled MCP tools, executes tool calls, and returns an async task ID.
- **Headers**: `X-API-Key: mrktplc_ck_...`
- **Request Body**:
  ```json
  {
    "message": "Fetch the balance sheet report from QuickBooks for this quarter.",
    "conversation_id": "conv-10293"
  }
  ```
- **Response `202 Accepted`**:
  ```json
  {
    "task_id": "task_8a7f92b1-4c3e-4f11-9a2b-1234567890ab",
    "status": "pending"
  }
  ```

#### `GET /api/v1/client/chat/{task_id}`
Poll the execution status and final response of a chat task.
- **Response `200 OK` (Completed)**:
  ```json
  {
    "task_id": "task_8a7f92b1-4c3e-4f11-9a2b-1234567890ab",
    "status": "completed",
    "response": "Here is the balance sheet summary for Q3...",
    "tool_calls_executed": [
      {
        "mcp_server": "quickbooks-online",
        "tool": "get_balance_sheet",
        "args": { "date_macro": "This Quarter" }
      }
    ]
  }
  ```

---

### WhatsApp Integration Endpoint

#### `GET /api/v1/client/mcps/{mcp_id}/whatsapp/qr`
Fetches a live QR code image/data from the WhatsApp Go bridge for linking the client's WhatsApp account.

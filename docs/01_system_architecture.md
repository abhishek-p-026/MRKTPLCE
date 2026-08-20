# System Architecture & Design

## Overview

MRKTPLCE is an enterprise-grade Agent Orchestration and Model Context Protocol (MCP) Marketplace platform. It enables administrators to manage MCP servers, open-source AI tools, third-party APIs, and client authentication, while exposing an isolated, multi-tenant Client Gateway API for client applications and AI agents.

### High-Level System Architecture Diagram (ASCII Line Diagram)

```
  +-----------------------------------------------------------------------------------+
  |                               CLIENT APPS & AGENTS                                |
  |  +-------------------------------------+    +----------------------------------+  |
  |  |        Client Application A         |    |       Client Application B       |  |
  |  +------------------+------------------+    +------------------+---------------+  |
  +---------------------+------------------------------------------+------------------+
                        |                                          |
                        | X-API-Key                                | X-API-Key
                        v                                          v
  +-----------------------------------------------------------------------------------+
  |                                PLATFORM SERVICES                                  |
  |                                                                                   |
  |  +---------------------------+            +------------------------------------+  |
  |  |   Admin Frontend (Svelte) |            |    Client Frontend (Svelte 5)      |  |
  |  |         Port :5173        |            |            Port :5174              |  |
  |  +-------------+-------------+            +-----------------+------------------+  |
  |                | JWT Bearer                                 | X-API-Key           |
  |                v                                            v                     |
  |  +---------------------------+            +------------------------------------+  |
  |  |   Admin Backend (FastAPI) |            |    Client Gateway API (FastAPI)    |  |
  |  |         Port :8000        |            |            Port :8001              |  |
  |  +-------------+-------------+            +-----------------+------------------+  |
  +----------------+--------------------------------------------+---------------------+
                   |                                            |
         +---------+----------------------+---------------------+----------+
         |                                |                                |
         v                                v                                v
  +-------------------------+  +-------------------------+  +-------------------------+
  |   agent_admin.db (DB)   |  |   agent_client.db (DB)  |  |   WhatsApp Bridge (Go)  |
  | [Control Plane Tables]  |  |  [Data Plane Tables]    |  | Port :8080 (whatsmeow)  |
  +-------------------------+  +-------------------------+  +-------------------------+
                                            |
         +----------------------------------+----------------------------------+
         |                                  |                                  |
         v                                  v                                  v
  +----------------------+    +----------------------+    +---------------------------+
  |  stdio Subprocesses  |    |  SSE HTTP Endpoint   |    |   platform_internal REST  |
  |  (Local Subprocess)  |    | (EventSource Stream) |    | (QuickBooks, Gmail, etc)  |
  +----------------------+    +----------------------+    +---------------------------+

## 6 Microservices Architecture

The platform runs as 6 orchestrated services managed via Docker Compose (`docker-compose.yml`):

| Service | Port | Technology | Role & Responsibilities |
| :--- | :--- | :--- | :--- |
| **`admin_frontend`** | `5173` | Svelte 5 + Vite + Tailwind CSS 4 | Admin Dashboard UI: Manage Users, MCP Servers, Tools, 3rd-Party APIs, Client Credentials, and System Metrics. |
| **`admin_backend`** | `8000` | Python 3.12 / FastAPI / SQLAlchemy 2 async | Control-plane API: User auth, database migrations, catalog management, seed initial data, Admin endpoints. |
| **`client_frontend`** | `5174` | Svelte 5 + Vite + Tailwind CSS 4 | Client Portal UI: Client-side integration management, OAuth connect/disconnect flows, and interactive AI Chat testbench. |
| **`client_backend`** | `8001` | Python 3.12 / FastAPI / SQLAlchemy 2 async | Client Gateway API: Credential verification (`X-API-Key`), multi-tenant client isolation, async chat task queue (`nlp_chat`), tool execution. |
| **`whatsapp_bridge`**| `8080` | Go (`whatsmeow`) | Go bridge service for WhatsApp QR code pairing and session linking. |
| **`startup_banner`** | — | Shell Script | One-shot service that prints platform access URLs on startup and exits cleanly. |

---

## Performance & Execution Line Diagrams

### 1. End-to-End Chat & Tool Execution Flow (ASCII Line Diagram)

```
  [ Client Application / User ]
               |
               |  1. POST /api/v1/client/chat (X-API-Key: mrktplc_ck_...)
               v
  [ Client Gateway API (:8001) ] ──────► 2. Validate API Key in [ agent_admin.db ]
               |
               |  3. Enqueue nlp_chat task & Return Task ID (202 Accepted)
               v
  [ Async Task Worker ]
               |
               |──────► 4. Read Enabled Tools from [ agent_client.db ] (ClientMCPAccess)
               |──────► 5. Send User Prompt + Filtered Schema to [ LLM Engine ]
               v
  [ LLM Engine (Gemini / OpenAI) ]
               |
               |  6. Decision: Execute Tool "get_balance_sheet" (MCP ID #2)
               v
  [ Provider Executor Engine ]
               |
               |──────► 7. Fetch Encrypted Credentials from [ agent_client.db ]
               |──────► 8. Fernet Decrypt OAuth2 Access Token & Realm ID
               |──────► 9. Send HTTP GET to Provider REST API (QuickBooks / Gmail)
               v
  [ 3rd-Party Provider REST API ] ─────► 10. Return JSON Payload
               |
               v
  [ Provider Executor Engine ] ────────► 11. Pass Tool Output back to [ LLM Engine ]
               |
               v
  [ LLM Engine ] ──────────────────────► 12. Synthesize Final Text Answer
               |
               v
  [ Async Task Queue ] ────────────────► 13. Update Task Status = "completed"
               ^
               |  14. GET /api/v1/client/chat/{task_id} (Polling)
  [ Client Application / User ]
```

```mermaid
sequenceDiagram
    autonumber
    actor Client as Client App / User
    participant Gateway as Client Gateway API (:8001)
    participant Auth as Auth Middleware
    participant ControlDB as Control DB (agent_admin.db)
    participant DataDB as Data DB (agent_client.db)
    participant TaskQueue as Async Task Worker
    participant LLM as LLM Engine (Gemini / OpenAI)
    participant Exec as Provider Executor
    participant ProviderAPI as 3rd-Party REST API (QuickBooks / Gmail)

    Client->>Gateway: POST /api/v1/client/chat (X-API-Key: mrktplc_ck_...)
    Gateway->>Auth: Validate X-API-Key
    Auth->>ControlDB: SELECT * FROM client_credentials WHERE api_key_raw=...
    ControlDB-->>Auth: ClientCredential Object (client_id = 5)
    Gateway->>TaskQueue: Enqueue nlp_chat task
    Gateway-->>Client: 202 Accepted (task_id: "task_abc123")

    TaskQueue->>ControlDB: Fetch active MCPServers & OpenSourceTools
    TaskQueue->>DataDB: SELECT * FROM client_mcp_access WHERE client_credential_id=5
    TaskQueue->>LLM: Pass user prompt + dynamically filtered tool definitions
    LLM-->>TaskQueue: Tool Call Requested: "get_balance_sheet" (MCP ID 2)

    TaskQueue->>Exec: execute_provider_tool(mcp_id=2, tool="get_balance_sheet")
    Exec->>DataDB: SELECT * FROM provider_connections WHERE client_credential_id=5 AND mcp_id=2
    DataDB-->>Exec: ProviderConnection (Encrypted tokens)
    Exec->>Exec: Fernet Decrypt Access Token & Realm ID
    Exec->>ProviderAPI: GET https://sandbox-quickbooks.api.intuit.com/v3/... (Authorization: Bearer <token>)
    ProviderAPI-->>Exec: 200 OK (JSON Payload)
    Exec-->>TaskQueue: Tool execution result payload

    TaskQueue->>LLM: Submit tool result payload
    LLM-->>TaskQueue: Final Synthesized Text Response
    TaskQueue->>TaskQueue: Store task completion state

    Client->>Gateway: GET /api/v1/client/chat/task_abc123
    Gateway-->>Client: 200 OK (status: "completed", response: "...")
```

---

### 2. High-Performance Execution & Dispatch Architecture (ASCII Line Diagram)

```
  +-----------------------------------------------------------------------------------+
  |                             INCOMING CLIENT REQUEST                               |
  +-----------------------------------------+-----------------------------------------+
                                            |
                                            v
  +-----------------------------------------------------------------------------------+
  | 1. API KEY VALIDATION (Fast DB Index Lookup on agent_admin.db)                    |
  +-----------------------------------------+-----------------------------------------+
                                            |
                    +-----------------------+-----------------------+
                    | Valid Key                                     | Invalid Key
                    v                                               v
  +------------------------------------+          +-----------------------------------+
  | 2. VERIFY PERMITTED CLIENT SCOPES  |          | HTTP 401 / 403 UNAUTHORIZED       |
  |    (ClientMCPAccess Data Plane)    |          +-----------------------------------+
  +-----------------+------------------+
                    |
                    v
  +-----------------------------------------------------------------------------------+
  | 3. ASSEMBLE DYNAMIC TOOL CAPABILITY SCHEMAS                                       |
  +-----------------------------------------+-----------------------------------------+
                                            |
                                            v
  +-----------------------------------------------------------------------------------+
  | 4. ASYNC WORKER TASK DISPATCH & PARALLEL MCP TRANSPORT ROUTING                     |
  |                                                                                   |
  |    +-------------------+    +----------------------+    +----------------------+  |
  |    | stdio Subprocess  |    |  SSE HTTP Stream     |    | platform_internal    |  |
  |    | (JSON-RPC Pipe)   |    | (Server-Sent Events) |    | (Async REST Pool)    |  |
  |    +---------+---------+    +----------+-----------+    +----------+-----------+  |
  +--------------|-------------------------|---------------------------|--------------+
                 |                         |                           |
                 +-------------------------+---------------------------+
                                           |
                                           v
  +-----------------------------------------------------------------------------------+
  | 5. AGGREGATE TOOL PAYLOADS -> PASS TO LLM COMPLETION ENGINE                       |
  +-----------------------------------------+-----------------------------------------+
                                            |
                                            v
  +-----------------------------------------------------------------------------------+
  | 6. SAVE RESULT TO TASK STORE & SERVE TO CLIENT VIA ASYNC POLLING                  |
  +-----------------------------------------------------------------------------------+
```

---

## Database Architecture & Engine Partitioning

The system utilizes SQLite with `aiosqlite` split cleanly across **two database files** to separate administrative control data from multi-tenant client runtime data:

```mermaid
graph LR
    subgraph Control Plane (agent_admin.db)
        U["users"]
        M["mcp_servers"]
        T["tools"]
        A["third_party_apis"]
        C["client_credentials"]
    end

    subgraph Data Plane (agent_client.db)
        P["provider_connections"]
        CA["client_mcp_access"]
    end

    AdminApp["Admin Backend (:8000)"] -->|engine| Control Plane
    AdminApp -->|engine_client| Data Plane
    ClientApp["Client Backend (:8001)"] -->|engine| Control Plane
    ClientApp -->|engine_client| Data Plane
```

### 1. Control-Plane Database (`agent_admin.db`)
Stores platform configuration and global registry metadata:
- **`users`**: Platform administrators and operators.
- **`mcp_servers`**: Registered MCP servers, transport types (`stdio`, `sse`, `platform_internal`), tool definitions, static configs.
- **`tools`**: Open-source AI tools catalog.
- **`third_party_apis`**: Direct OpenAPI/REST 3rd-party API registrations.
- **`client_credentials`**: Client API keys (`mrktplc_ck_...`), scopes, active status.

### 2. Data-Plane Database (`agent_client.db`)
Stores per-client, multi-tenant state and encrypted credentials:
- **`provider_connections`**: Stores encrypted per-client credentials (API keys, OAuth2 access/refresh tokens, realm/tenant IDs). Unique constraint on `(client_credential_id, mcp_id)`.
- **`client_mcp_access`**: Tracks per-client enable/disable state for each registered MCP server. Unique constraint on `(client_credential_id, mcp_id)`.

---

## Data Models Summary

```mermaid
erDiagram
    ClientCredential ||--o{ ProviderConnection : "owns"
    ClientCredential ||--o{ ClientMCPAccess : "configures"
    MCPServer ||--o{ ProviderConnection : "authenticated for"
    MCPServer ||--o{ ClientMCPAccess : "scoped by"

    ClientCredential {
        int id PK
        string client_name
        string api_key_masked
        string api_key_raw UK
        json scopes
        boolean is_active
    }

    MCPServer {
        int id PK
        string name UK
        string transport_type
        string provider
        json config
        json env_vars
        json capabilities
        string status
    }

    ProviderConnection {
        int id PK
        int client_credential_id FK
        int mcp_id FK
        string provider
        string auth_scheme
        json credentials_encrypted
        json tokens_encrypted
        string realm_id
        boolean is_connected
    }

    ClientMCPAccess {
        int id PK
        int client_credential_id FK
        int mcp_id FK
        boolean enabled
    }
```

---

## Security & Encryption Architecture

- **Fernet Encryption**: Sensitive credentials (client secrets, OAuth2 refresh tokens, access tokens, third-party API keys) are encrypted using symmetric Fernet encryption before being written to `agent_client.db`.
- **Key Derivation**: The encryption key is derived from `SECRET_KEY` via `HKDF` if `ENCRYPTION_KEY` is not explicitly set in `.env`.
- **Client API Key Masking**: Client API keys follow the format `mrktplc_ck_<hex32>`. The raw key is verified via fast database index lookup, while masked strings (`mrktplc_ck_****_8f92`) are displayed in the Admin UI.

---

## Transport Types & Execution Modes

MRKTPLCE supports 4 distinct MCP execution transports:

1. **`stdio`**: Spawns an isolated local subprocess (e.g. `npx -y @modelcontextprotocol/server-memory` or local Python script). Communication happens over Standard I/O via JSON-RPC 2.0.
2. **`sse`**: Connects via Server-Sent Events (SSE) to an external HTTP MCP server endpoint.
3. **`websocket`**: Reserved for full-duplex WebSocket MCP protocol connections.
4. **`platform_internal`**: Generic, config-driven REST execution engine ([provider_executor.py](file:///home/AbhishekPrajapati/Desktop/MRKTPLCE/backend/admin/app/services/provider_executor.py)). Automatically renders HTTP requests based on JSON schemas stored in `MCPServer.config`, injecting decrypted OAuth2 tokens or API keys on the fly.

# MRKTPLCE — System Design & Architecture

## 1. High-Level Architecture

### 1.1 End-to-End Message Flow

```text
┌──────────────────┐      HTTPS :5173      ┌──────────────────────────────┐
│  Admin Browser   │ ─────────────────────▶│ admin_frontend :5173         │
└──────────────────┘                       │ Svelte + nginx                │
                                           └──────────────┬───────────────┘
                                                          │ HTTP :8000
                                                          │ JWT Bearer
                                                          ▼
                                           ┌──────────────────────────────┐
                                           │ admin_backend :8000          │
                                           │ FastAPI                      │
                                           └──────────────┬───────────────┘
                                                          │
                                                          ▼
                                           ┌──────────────────────────────┐
                                           │ agent_admin.db               │
                                           │ Control Plane                │
                                           └──────────────────────────────┘


┌──────────────────┐      HTTPS :5174      ┌──────────────────────────────┐
│  Client Browser  │ ─────────────────────▶│ client_frontend :5174        │
└──────────────────┘                       │ Svelte + nginx                │
                                           └──────────────┬───────────────┘
                                                          │ HTTP :8001
                                                          │ X-Client-Key
                                                          ▼
                                           ┌──────────────────────────────┐
                                           │ client_backend :8001         │
                                           │ FastAPI Client Gateway       │
                                           └───────┬──────────┬───────────┘
                                                   │          │
                                                   ▼          ▼
                                      ┌────────────────┐  ┌────────────────┐
                                      │ agent_admin.db │  │ agent_client.db│
                                      │ Control Plane  │  │ Data Plane     │
                                      └────────────────┘  └────────────────┘

                                           │
                                           ▼
                              ┌───────────────────────────┐
                              │ MCP / Integration Layer   │
                              └─────────────┬─────────────┘
                                            │
                         ┌──────────────────┼──────────────────┐
                         ▼                  ▼                  ▼
                ┌────────────────┐ ┌────────────────┐ ┌──────────────────┐
                │ stdio MCP      │ │ SSE / HTTP MCP │ │ platform_internal│
                │ spawned process│ │ remote server  │ │ Provider Executor│
                └────────────────┘ └────────────────┘ └────────┬─────────┘
                                                                │
                                                                ▼
                                                        Third-party REST APIs

                         client_backend
                              │
                 ┌────────────┴────────────┐
                 ▼                         ▼
       ┌─────────────────────┐   ┌─────────────────────┐
       │ whatsapp_bridge     │   │ LLM Provider        │
       │ :8080 Go/whatsmeow  │   │ OpenAI-compatible   │
       └──────────┬──────────┘   └─────────────────────┘
                  │
                  ▼
             ┌──────────┐
             │ WhatsApp │
             └──────────┘
```

### 1.2 Layered Architecture

```text
┌──────────────────────────────────────────────────────────────────────────┐
│                              BROWSERS                                    │
├───────────────────────────────┬──────────────────────────────────────────┤
│ Admin Browser                 │ Client Browser                           │
└───────────────┬───────────────┴───────────────────────┬──────────────────┘
                │                                       │
                ▼                                       ▼
┌───────────────────────────────┐       ┌──────────────────────────────────┐
│ admin_frontend :5173         │       │ client_frontend :5174             │
│ Svelte 5 / Vite / Tailwind   │       │ Svelte 5 / Vite / Tailwind       │
│ nginx                         │       │ nginx                             │
└───────────────┬───────────────┘       └────────────────┬─────────────────┘
                │                                        │
                ▼                                        ▼
┌───────────────────────────────┐       ┌──────────────────────────────────┐
│ admin_backend :8000          │       │ client_backend :8001              │
│ FastAPI                       │       │ FastAPI                           │
│ JWT / CRUD / ping / discover │       │ Client Key / Chat / OAuth / MCP  │
└───────────────┬───────────────┘       └──────────────┬─────────┬─────────┘
                │                                      │         │
        ┌───────┴────────┐                    ┌────────┘         └─────────┐
        ▼                ▼                    ▼                            ▼
┌───────────────┐ ┌───────────────┐  ┌───────────────┐          ┌────────────────┐
│agent_admin.db │ │agent_client.db│  │ MCP Runtime   │          │Provider        │
│Control Plane  │ │Data Plane     │  │               │          │Executor        │
└───────────────┘ └───────────────┘  └───────────────┘          └────────────────┘

                                         ┌──────────────────┐   ┌───────────────┐
                                         │ WhatsApp Bridge  │   │ LLM Provider  │
                                         │ :8080            │   │               │
                                         └──────────────────┘   └───────────────┘
```

## 2. Service Inventory

| Service | Port | Technology | Responsibility |
|---|---:|---|---|
| `admin_frontend` | 5173 | Svelte 5 / nginx | Admin operator UI |
| `admin_backend` | 8000 | FastAPI / SQLAlchemy 2 async | Admin API and shared gateway |
| `client_frontend` | 5174 | Svelte 5 / nginx | Client UI |
| `client_backend` | 8001 | FastAPI / SQLAlchemy 2 async | Client gateway |
| `whatsapp_bridge` | 8080 | Go / whatsmeow | Per-client WhatsApp sessions |
| `startup_banner` | — | Alpine | Prints ready URLs |

## 3. Database Architecture

```text
                    ┌───────────────────────────────┐
                    │       CONTROL PLANE            │
                    │       agent_admin.db           │
                    ├───────────────────────────────┤
                    │ users                          │
                    │ open_source_tools              │
                    │ mcp_servers                    │
                    │ third_party_apis               │
                    │ client_credentials             │
                    └──────────────┬────────────────┘
                                   │
              ┌────────────────────┼────────────────────┐
              │                    │                    │
              │ client_credential_id                   │ mcp_id
              ▼                    ▼                    ▼
       ┌────────────────────────────────────────────────────┐
       │                  DATA PLANE                         │
       │                  agent_client.db                    │
       ├────────────────────────────────────────────────────┤
       │ provider_connections                               │
       │ client_mcp_access                                  │
       │ chat_threads                                       │
       │ chat_messages                                      │
       └────────────────────────────────────────────────────┘

Relationships:
  client_credentials ────────────────▶ provider_connections
  mcp_servers ───────────────────────▶ provider_connections
  client_credentials ────────────────▶ client_mcp_access
  mcp_servers ───────────────────────▶ client_mcp_access
  client_credentials ────────────────▶ chat_threads
  chat_threads ──────────────────────▶ chat_messages
```

### 3.1 Control/Data Plane Split

```text
┌──────────────────────────────────────────────────────┐
│ CONTROL PLANE — agent_admin.db                       │
├──────────────────────────────────────────────────────┤
│ users                                                │
│ open_source_tools                                    │
│ mcp_servers                                          │
│ third_party_apis                                     │
│ client_credentials                                   │
└──────────────────────────┬───────────────────────────┘
                           │
                           │ client_credential_id / mcp_id
                           ▼
┌──────────────────────────────────────────────────────┐
│ DATA PLANE — agent_client.db                         │
├──────────────────────────────────────────────────────┤
│ provider_connections                                 │
│ client_mcp_access                                    │
│ chat_threads                                         │
│ chat_messages                                        │
└──────────────────────────────────────────────────────┘

client_credentials ────────┐
                            ├──▶ provider_connections
mcp_servers ────────────────┘

client_credentials ────────┐
                            ├──▶ client_mcp_access
mcp_servers ────────────────┘

client_credentials ────────▶ chat_threads
chat_threads ──────────────▶ chat_messages
```

> `init_db()` creates only the tables belonging to each engine. A misrouted query fails loudly instead of silently creating/reading a shadow table.

## 4. Core Runtime Flows

### 4.1 Admin Authentication

```text
ADMIN AUTHENTICATION FLOW

┌──────────────────┐
│ Admin Operator   │
└────────┬─────────┘
         │ POST /api/v1/auth/login
         │ email + password
         ▼
┌────────────────────────┐
│ admin_backend :8000    │
└────────┬───────────────┘
         │ SELECT user
         ▼
┌────────────────────────┐
│ agent_admin.db         │
│ users                  │
└────────┬───────────────┘
         │ user + bcrypt hash
         ▼
┌────────────────────────┐
│ Verify password        │
│ Create JWT HS256       │
│ Expiry: 24 hours       │
└────────┬───────────────┘
         │ JWT
         ▼
┌──────────────────┐
│ Admin Operator   │
└────────┬─────────┘
         │ GET /api/v1/users
         │ Authorization: Bearer JWT
         ▼
┌────────────────────────┐
│ decode_token()         │
│ get_current_admin()    │
└────────┬───────────────┘
         │ role == admin
         ▼
┌────────────────────────┐
│ agent_admin.db         │
│ SELECT users           │
└────────┬───────────────┘
         ▼
     UserResponse[]
```

### 4.2 Client Authentication

```text
CLIENT AUTHENTICATION FLOW

┌──────────────────┐
│ Client App       │
└────────┬─────────┘
         │ X-Client-Key: mrktplc_ck_...
         ▼
┌────────────────────────┐
│ client_backend :8001   │
└────────┬───────────────┘
         │ Lookup key + is_active
         ▼
┌────────────────────────┐
│ agent_admin.db         │
│ client_credentials     │
└────────┬───────────────┘
         │
         ▼
      ┌───────────────┐
      │ Valid + active│
      │ ?             │
      └───────┬───────┘
          Yes │       │ No
              │       └──────────────▶ 401 Invalid / revoked
              ▼
       Allow gateway
         endpoints
```

### 4.3 MCP Runtime

```text
MCP RUNTIME FLOW

┌────────────────────┐
│ Client Gateway     │
└─────────┬──────────┘
          │ discover_tools(server, connection)
          ▼
┌────────────────────┐
│ MCP Runtime        │
└─────────┬──────────┘
          │ Resolve client credentials
          ▼
┌────────────────────┐
│ Crypto / Credentials│
└─────────┬──────────┘
          │ decrypted runtime values
          ▼
┌────────────────────┐
│ Auth Fingerprint   │
└─────────┬──────────┘
          │
          ▼
┌────────────────────────────────────┐
│ Spawn stdio / connect SSE / HTTP   │
└───────────────┬────────────────────┘
                ▼
         ┌──────────────┐
         │ MCP Server   │
         └──────┬───────┘
                │ initialize()
                ▼
         ┌──────────────┐
         │ tools/list   │
         └──────┬───────┘
                │ tools/prompts/resources
                ▼
┌──────────────────────────┐
│ Normalized capabilities  │
└──────────────────────────┘

Tool execution:
Client Gateway → MCP Runtime → MCP Server
                              │
                              ▼
                         tools/call
                              │
                              ▼
                       Normalized Result
```

```text
MCP SESSION POOL

Gateway Request
      │
      ▼
┌──────────────────────────────┐
│ Session Key                  │
│ (server_id, client_id)       │
└──────────────┬───────────────┘
               ▼
       ┌─────────────────┐
       │ Session exists? │
       └───────┬─────────┘
          No   │   Yes
               │
       ┌───────┘ └──────────────────────┐
       ▼                                ▼
┌───────────────┐              ┌──────────────────┐
│ Create pooled │              │ Compare auth     │
│ session       │              │ fingerprint      │
└───────┬───────┘              └────────┬─────────┘
        │                         Same   │   Changed
        │                                │
        │                         ┌──────┘
        │                         ▼
        │                  ┌──────────────┐
        │                  │ Evict session│
        │                  └──────┬───────┘
        │                         │
        └─────────────────────────┘
                    │
                    ▼
             ┌──────────────┐
             │ Call MCP tool│
             └──────┬───────┘
                    ▼
             ┌──────────────┐
             │ Normalized   │
             │ result       │
             └──────────────┘
```

### 4.4 Platform-Internal Provider Execution

```text
PLATFORM-INTERNAL PROVIDER FLOW

┌────────────────────┐
│ Client Gateway     │
└─────────┬──────────┘
          │ load_provider_config()
          ▼
┌────────────────────┐
│ Provider Config    │
└─────────┬──────────┘
          │
          ▼
┌────────────────────────────┐
│ ProviderConnection         │
│ credentials / tokens       │
└─────────────┬──────────────┘
              │
              ▼
       ┌──────────────────┐
       │ Token expiry     │
       │ < 60 seconds?    │
       └───────┬──────────┘
           Yes │       No
               │       │
               ▼       │
        Refresh token  │
               │       │
               └───┬───┘
                   ▼
┌──────────────────────────────┐
│ Render HTTP template         │
│ method / path / query / body │
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ Provider Executor            │
│ Apply authentication         │
└──────────────┬───────────────┘
               │ HTTP
               ▼
┌──────────────────────────────┐
│ External Provider REST API   │
└──────────────┬───────────────┘
               │ JSON response
               ▼
┌──────────────────────────────┐
│ Result + status              │
└──────────────┬───────────────┘
               ▼
       Gateway envelope
```

```text
PLATFORM-INTERNAL MCP

┌────────────────────────────────────┐
│ MCP: platform_internal             │
└──────────────────┬─────────────────┘
                   ▼
┌────────────────────────────────────┐
│ Config-driven Provider Contract    │
└──────────────────┬─────────────────┘
                   ▼
          ┌─────────────────┐
          │ auth_scheme     │
          └───────┬─────────┘
        ┌─────────┼──────────┐
        ▼         ▼          ▼
   oauth2       api_key     none
        │         │          │
        ▼         ▼          ▼
   Bearer       API key    No auth
        │         │          │
        └─────────┼──────────┘
                  ▼
       ┌────────────────────┐
       │ Render HTTP        │
       │ template           │
       └─────────┬──────────┘
                 ▼
       ┌────────────────────┐
       │ Provider Executor  │
       └─────────┬──────────┘
                 ▼
       ┌────────────────────┐
       │ Provider REST API  │
       └────────────────────┘
```

### 4.5 OAuth2 Provider Connection

```text
OAUTH2 CONNECTION FLOW

┌──────────────────┐
│ Client Browser   │
└────────┬─────────┘
         │ GET provider config
         ▼
┌────────────────────────┐
│ Client Backend :8001   │
└────────┬───────────────┘
         │ Public config
         ▼
┌──────────────────┐
│ Client Browser   │
└────────┬─────────┘
         │ POST /connect
         │ credentials + environment
         ▼
┌────────────────────────┐
│ Encrypt credential     │
│ fields                  │
│ Sign state (TTL 600s)  │
└────────┬───────────────┘
         │ authorization_url + state
         ▼
┌──────────────────────┐
│ OAuth Provider       │
└──────────┬───────────┘
           │ callback code + state
           ▼
┌────────────────────────┐
│ Client Backend         │
│ Verify signed state    │
└────────┬───────────────┘
         │ Token exchange
         ▼
┌──────────────────────┐
│ OAuth Provider       │
└──────────┬───────────┘
           │ access + refresh token
           ▼
┌──────────────────────────────┐
│ agent_client.db              │
│ encrypted tokens             │
│ realm / expiry / connection  │
└──────────────┬───────────────┘
               ▼
        Evict pooled session
               │
               ▼
      Connected / auto-close
```

### 4.6 WhatsApp Personal Bridge

```text
WHATSAPP PERSONAL BRIDGE FLOW

┌──────────────────┐
│ Client UI        │
└────────┬─────────┘
         │ POST /whatsapp/link
         ▼
┌────────────────────────┐
│ Client Backend :8001   │
└────────┬───────────────┘
         │ Ensure ProviderConnection
         │ POST /api/sessions/{client_id}/link
         ▼
┌────────────────────────┐
│ whatsapp_bridge :8080  │
│ Go / whatsmeow          │
└────────┬───────────────┘
         │ QR ready
         ▼
┌──────────────────┐
│ Client UI        │
└────────┬─────────┘
         │ GET /whatsapp/qr
         ▼
┌────────────────────────┐
│ whatsapp_bridge        │
└────────┬───────────────┘
         │ QR PNG
         ▼
┌──────────────────┐
│ Client UI        │
└────────┬─────────┘
         │ Poll status every 3s
         ▼
┌────────────────────────┐
│ Client Backend         │
└────────┬───────────────┘
         │ GET bridge status
         ▼
┌────────────────────────┐
│ whatsapp_bridge        │
└────────┬───────────────┘
         │ linked / connected
         ▼
      Client UI
```

### 4.7 NLP Chat Agent Loop

```text
NLP CHAT AGENT LOOP

┌────────────────────────────┐
│ POST /client/chat          │
│ User message               │
└─────────────┬──────────────┘
              ▼
┌────────────────────────────┐
│ Create owner-scoped task   │
└─────────────┬──────────────┘
              ▼
┌────────────────────────────┐
│ Return task_id + queued    │
└─────────────┬──────────────┘
              ▼
┌────────────────────────────┐
│ LLM Router                 │
│ Public tool manifest only  │
└─────────────┬──────────────┘
              ▼
       ┌──────────────┐
       │ Tool call?   │
       └──────┬───────┘
          Yes │       │ No
              │       └──────────────────┐
              ▼                          │
┌────────────────────────────┐            │
│ Normalize tool name       │            │
│ + parameters               │            │
└─────────────┬──────────────┘            │
              ▼                           │
┌────────────────────────────┐            │
│ Execute MCP / Provider    │            │
│ tool                       │            │
└─────────────┬──────────────┘            │
              ▼                           │
┌────────────────────────────┐            │
│ Store tool result          │            │
└─────────────┬──────────────┘            │
              ▼                           │
       ┌──────────────┐                   │
       │ Steps < 6?   │                   │
       └──────┬───────┘                   │
          Yes │       │ No                │
              │       └───────────────────┤
              └──────────▶ LLM Router     │
                                         │
                                         ▼
                              ┌──────────────────────┐
                              │ LLM Summarizer       │
                              └──────────┬───────────┘
                                         ▼
                              ┌──────────────────────┐
                              │ Task = done          │
                              └──────────┬───────────┘
                                         ▼
                              GET /client/chat/{id}
                                         │
                                         ▼
                              Reply + tool calls
                              + tool results
```

## 5. Security Architecture

```text
SECURITY DECISION FLOW

ADMIN PLANE
───────────
┌──────────────────────────────┐
│ Authorization: Bearer JWT    │
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ decode_token                 │
└──────────────┬───────────────┘
          ┌────┴────┐
       Invalid     Valid
          │           │
          ▼           ▼
        401      ┌───────────────┐
                 │ role == admin?│
                 └───────┬───────┘
                     Yes │ No
                         │
                  ┌──────┴───────┐
                  ▼              ▼
              Allow routes      403
              /users etc.      Forbidden


CLIENT PLANE
────────────
┌──────────────────────────────┐
│ X-Client-Key: mrktplc_ck_*   │
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ Lookup api_key_raw           │
│ + is_active                  │
└──────────────┬───────────────┘
          ┌────┴────┐
        Match     No match
          │           │
          ▼           ▼
   Gateway access    401
```

### 5.1 Security Controls

```text
mindmap
  root((MRKTPLCE Security))
    Authentication
      JWT HS256
      24h expiry
      bcrypt passwords
      X-Client-Key
    Secrets
      Fernet encryption
      Masked API keys
      Raw key shown once
      Encrypted OAuth tokens
    OAuth
      Signed state
      600s TTL
      Credential binding
      Refresh token rotation
    Isolation
      Per-client ProviderConnection
      Per-client MCP access
      Owner-scoped chat tasks
      Per-client MCP sessions
    Runtime Hygiene
      Auth fingerprint
      Credential file cleanup
      Token-store cleanup
      No secrets in public tool manifest
    Authorization
      Client scopes
      MCP enabled overrides
      Admin role checks
```

## 6. Deployment Topology

```text
DOCKER DEPLOYMENT TOPOLOGY

                         ┌─────────────────────────────┐
                         │        Docker Host           │
                         │        Bridge Network        │
                         └──────────────┬──────────────┘
                                        │
        ┌───────────────────────────────┼───────────────────────────────┐
        │               │               │               │               │
        ▼               ▼               ▼               ▼               ▼
┌──────────────┐ ┌──────────────┐ ┌──────────────┐ ┌──────────────┐ ┌──────────────┐
│admin_frontend│ │admin_backend │ │client_backend│ │client_frontend││whatsapp_bridge│
│5173 → nginx  │ │8000          │ │8001          │ │5174 → nginx  ││8080          │
└──────┬───────┘ └──────┬───────┘ └──────┬───────┘ └──────────────┘ └──────┬───────┘
       │                │                │                                   │
       │ API            │                │ API                               │
       └───────────────▶│                │◀──────────────────────────────────┘
                        │                │
                        │                │
                        ▼                ▼
                /var/run/docker.sock
                spawn / connect MCP

Bind Mounts / Volumes
─────────────────────
./backend ───────────────────────────────▶ admin_backend
./backend ───────────────────────────────▶ client_backend
./mcp-servers ───────────────────────────▶ admin_backend
./mcp-servers ───────────────────────────▶ client_backend
WhatsApp session store ──────────────────▶ whatsapp_bridge
```

### 6.1 Docker Service Dependency Flow

```text
DOCKER SERVICE REQUEST FLOW

                         ┌────────────────┐
                         │ Browser Traffic│
                         └───────┬────────┘
                           ┌─────┴─────┐
                           ▼           ▼
                 ┌──────────────┐ ┌───────────────┐
                 │admin_frontend│ │client_frontend│
                 └──────┬───────┘ └───────┬───────┘
                        │                  │
                        ▼                  ▼
                 ┌──────────────┐ ┌───────────────┐
                 │admin_backend │ │client_backend │
                 └──────┬───────┘ └───────┬───────┘
                        │          ┌───────┼─────────────┐
                        │          │       │             │
                        ▼          ▼       ▼             ▼
                 ┌────────────┐ ┌──────┐ ┌──────────┐ ┌──────────────┐
                 │agent_admin │ │agent │ │Provider  │ │WhatsApp      │
                 │.db         │ │client│ │Executor  │ │Bridge        │
                 └────────────┘ │.db   │ └────┬─────┘ └──────┬───────┘
                                └──────┘      │              │
                                              ▼              ▼
                                       External APIs     WhatsApp

admin_backend ──▶ MCP Runtime ──▶ stdio / SSE / HTTP MCPs
client_backend ─▶ MCP Runtime ──▶ stdio / SSE / HTTP MCPs
client_backend ─▶ LLM Provider ──▶ Gemini / OpenAI / OpenRouter / Groq /
                                   Ollama / Azure
```

## 7. Complete Request-to-Provider Flow

```text
COMPLETE CLIENT REQUEST FLOW

┌──────────────────┐
│ Client Browser   │
└────────┬─────────┘
         │
         ▼
┌──────────────────────────┐
│ client_frontend :5174    │
└────────┬─────────────────┘
         │ X-Client-Key
         ▼
┌──────────────────────────┐
│ client_backend :8001     │
└────────┬─────────────────┘
         │
    ┌────┴─────────────────────────┐
    │                              │
    ▼                              ▼
┌───────────────────┐      ┌──────────────────────┐
│ MCP Catalog       │      │ Client Access State  │
│ agent_admin.db    │      │ agent_client.db      │
└─────────┬─────────┘      └──────────┬───────────┘
          └──────────────┬────────────┘
                         ▼
                 ┌────────────────┐
                 │ MCP type?      │
                 └───────┬────────┘
             ┌───────────┼──────────────┐
             ▼           ▼              ▼
       stdio/SSE/HTTP  platform_internal WhatsApp
             │           │              │
             ▼           ▼              ▼
       MCP Runtime  Provider Executor  WhatsApp Bridge
             │           │              │
             ▼           ▼              ▼
        MCP Server   Provider API     WhatsApp
             │           │              │
             └───────────┼──────────────┘
                         ▼
              ┌──────────────────────┐
              │ Normalized Tool      │
              │ Result               │
              └──────────┬───────────┘
                         ▼
              client_backend
                         │
                         ▼
              client_frontend
                         │
                         ▼
                  Client Browser
```

## 8. NLP + MCP + Provider Unified Architecture

```text
UNIFIED NLP + MCP + PROVIDER ARCHITECTURE

┌──────────────────────┐
│ User Message         │
└──────────┬───────────┘
           ▼
┌──────────────────────┐
│ Async Chat Task      │
└──────────┬───────────┘
           ▼
┌──────────────────────┐
│ LLM Router           │
│ Public tool manifest │
└──────────┬───────────┘
           ▼
┌──────────────────────┐
│ Tool Selection       │
└──────────┬───────────┘
           │
     ┌─────┼───────────────┐
     ▼     ▼               ▼
┌────────┐ ┌────────────┐ ┌──────────────┐
│MCP Tool│ │Provider Tool│ │WhatsApp Tool │
└───┬────┘ └─────┬──────┘ └──────┬───────┘
    │            │               │
    ▼            ▼               ▼
┌──────────┐ ┌──────────────┐ ┌─────────────┐
│MCP       │ │Provider      │ │WhatsApp     │
│Runtime   │ │Executor      │ │Bridge       │
└────┬─────┘ └──────┬───────┘ └──────┬──────┘
     │              │                │
     ▼              ▼                ▼
stdio/SSE/HTTP   REST APIs        WhatsApp
     │              │                │
     └──────────────┼────────────────┘
                    ▼
          ┌────────────────────┐
          │ Tool Result        │
          └─────────┬──────────┘
                    │
                    ▼
              Async Chat Task
                    │
          ┌─────────┴─────────┐
          │ Done or max 6?    │
          └─────────┬─────────┘
                    ▼
          ┌────────────────────┐
          │ LLM Summary        │
          └─────────┬──────────┘
                    ▼
          ┌────────────────────┐
          │ Client Response    │
          └────────────────────┘
```

## 9. Configuration Flow

```text
CONFIGURATION FLOW

┌──────────────────────────────┐
│ Root .env                    │
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ Shared Config                │
└──────────────┬───────────────┘
               │
   ┌───────────┼───────────────┬────────────────┬──────────────────┐
   ▼           ▼               ▼                ▼                  ▼
SECRET_KEY  ENCRYPTION_KEY  DATABASE_URL_*   OAuth Redirect     LLM / WhatsApp
   │           │               │                │                  │
   ▼           ▼          ┌────┴────┐           ▼                  ▼
JWT Signing  Fernet      ADMIN    CLIENT     OAuth            Provider
             Encryption    │         │       callback          settings
                           ▼         ▼
                    agent_admin.db  agent_client.db
```

## 10. Testing Architecture

```text
TESTING ARCHITECTURE

┌──────────────────────┐
│ pytest + asyncio     │
└──────────┬───────────┘
           │
 ┌─────────┼───────────┬────────────┬──────────────┬──────────────┐
 ▼         ▼           ▼            ▼              ▼              ▼
admin    crypto    provider_auth  oauth_flow   provider_exec   stdio_seed
test     test         test          test          test            test
 │         │           │            │              │              │
 ▼         ▼           ▼            ▼              ▼              ▼
CRUD    Fernet     OAuth helpers  Mock OAuth   Auth + transform  stdio OAuth

                    ┌───────────────┐
                    │ chat_routing  │
                    └───────┬───────┘
                            ▼
                    Manifest routing

                    ┌────────────────────┐
                    │ client_gateway_real │
                    └─────────┬──────────┘
                              ▼
                       Gateway integration

                    ┌──────────────────────────────┐
                    │ tests/fixtures/presets/*.json│
                    └──────────────┬───────────────┘
                                   ▼
                    Gmail / WhatsApp / Notion /
                    QuickBooks / API-key providers
```

## 11. Directory Architecture

```text
DIRECTORY ARCHITECTURE

MRKTPLCE/
│
├── backend/
│   ├── admin/
│   │   └── app/
│   │       ├── core/          # config, crypto, database, security, logging
│   │       ├── models/        # SQLAlchemy models (incl. ChatThread/ChatMessage)
│   │       ├── schemas/       # Pydantic schemas
│   │       ├── api/v1/        # API routers (incl. client_gateway + providers)
│   │       ├── services/      # runtime (mcp_runtime/ package), providers, chat(shim), chat_history,
│   │       │   │              #   chat_tasks (in-memory task registry), access
│   │       │   └── nlp/       # planner, prompts, llm_client, manifest, routing,
│   │       │                   #   tool_executor, diagram (nlp_chat lives here)
│   │       │   └── mcp_runtime/  # stdio, sse, pool, catalog (MCP session runtime)
│   │       ├── seed.py
│   │       └── registry.py
│   │
│   └── client/
│       └── app/
│           ├── main.py        # slim entrypoint: lifespan, CORS, middleware,
│           │                  #   includes gateway.v1 + shared providers router
│           └── gateway/v1/    # client-owned modular routers
│               ├── __init__.py
│               ├── helpers.py # shared whatsapp/provider helpers
│               ├── auth.py    # /client/auth/verify
│               ├── services.py# /client/services + /{slug}/call
│               ├── mcps.py    # /client/mcps list + connect/disconnect/discover/call
│               ├── whatsapp.py# /client/mcps/{id}/whatsapp/{link,qr,status,unlink}
│               ├── tools.py   # /client/tools + /{slug}/execute
│               └── chat.py    # /client/chat + /threads + /history + /{task_id}
│
├── frontend/
│   ├── admin/                  # Svelte admin UI
│   └── client/                 # Svelte client UI
│
├── mcp-servers/
│   ├── quickbooks-online-mcp-server/
│   └── whatsapp-mcp/
│
├── docker-compose.yml
├── Makefile
└── scripts/
    ├── migrate_split_db.py
    └── smoke_test_split.py
```

## 12. Architecture Summary

```text
MRKTPLCE — FINAL ARCHITECTURE

┌─────────────────────────────────────────────────────────────────────┐
│ USER EXPERIENCE                                                     │
│                                                                     │
│  ┌──────────────────┐                  ┌──────────────────┐         │
│  │ Admin UI         │                  │ Client UI        │         │
│  └────────┬─────────┘                  └────────┬─────────┘         │
└───────────┼─────────────────────────────────────┼───────────────────┘
            │                                     │
            ▼                                     ▼
┌─────────────────────────────────────────────────────────────────────┐
│ API LAYER                                                           │
│                                                                     │
│  ┌────────────────────┐              ┌──────────────────────────┐   │
│  │ Admin Backend      │              │ Client Gateway            │   │
│  │ FastAPI :8000      │              │ FastAPI :8001             │   │
│  └─────────┬──────────┘              └────────────┬─────────────┘   │
└────────────┼──────────────────────────────────────┼─────────────────┘
             │                                      │
             ▼                                      ▼
┌─────────────────────────────────────────────────────────────────────┐
│ PERSISTENCE                                                          │
│                                                                     │
│  ┌──────────────────────┐              ┌─────────────────────────┐  │
│  │ Control Plane DB     │              │ Data Plane DB            │  │
│  │ agent_admin.db       │              │ agent_client.db          │  │
│  └──────────────────────┘              └─────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────┘
             │                                      │
             │                                      ▼
             │                         ┌────────────────────────────┐
             │                         │ ORCHESTRATION              │
             │                         │                            │
             │                         │ MCP Runtime                │
             │                         │ Async NLP Agent            │
             │                         │ Provider Executor           │
             │                         └─────────────┬──────────────┘
             │                                       │
             │                         ┌─────────────┼──────────────┐
             │                         ▼             ▼              ▼
             │                    MCP Servers   Third-party APIs   LLM
             │                         │             │              │
             │                         │             │              │
             └─────────────────────────┴─────────────┴──────────────┘
                                               │
                                               ▼
                                      ┌─────────────────────┐
                                      │ WhatsApp Bridge     │
                                      │ Go / whatsmeow      │
                                      └─────────────────────┘

PRIMARY FLOW
────────────
Admin UI
  │
  ▼
Admin Backend ────────▶ Control Plane DB
  │
  └────────────────────▶ MCP Runtime

Client UI
  │
  ▼
Client Gateway ───────▶ Control Plane DB
  │
  ├───────────────────▶ Data Plane DB
  ├───────────────────▶ MCP Runtime ───────▶ MCP Servers
  ├───────────────────▶ Provider Executor ─▶ Third-party APIs
  ├───────────────────▶ Async NLP Agent ───▶ LLM Providers
  └───────────────────▶ WhatsApp Bridge ───▶ WhatsApp
```

### Key Architectural Properties

- **Two-engine SQLite split:** control-plane catalog/configuration is isolated from per-client runtime state.
- **Unified client gateway:** browser clients use a single authenticated API surface for catalog, MCP execution, provider OAuth, WhatsApp, and NLP chat.
- **Transport-aware MCP runtime:** supports stdio, SSE, and streamable HTTP with pooled per-client sessions.
- **Config-driven providers:** platform-internal integrations use declarative authentication and HTTP tool definitions.
- **Per-client isolation:** credentials, provider connections, MCP access, chat tasks, and MCP sessions are scoped to the client credential.
- **Bounded agent execution:** NLP routing is limited to six tool-execution steps before summarization.
- **Encrypted secrets:** Fernet protects API keys, OAuth tokens, and provider credential fields.
- **Dockerized deployment:** frontends, backends, WhatsApp bridge, MCP servers, databases, and runtime dependencies operate within the Docker topology.

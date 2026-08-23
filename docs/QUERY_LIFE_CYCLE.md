## USER → AUTH → MCP DISCOVERY → LLM → TOOL → MCP → RESULT → LLM

```text
================================================================================
             MRKTPLCE — COMPLETE NLP QUERY LIFE-CYCLE
        USER → AUTH → MCP DISCOVERY → LLM → TOOL → MCP → RESULT → LLM
================================================================================


┌──────────────────────────────────────────────────────────────────────────────┐
│                              1. USER                                         │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │
                                   │ Natural Language Query
                                   │
                                   │ "Send an email to John saying
                                   │  meeting is at 5 PM"
                                   ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                         2. CLIENT FRONTEND                                   │
│                              Svelte                                           │
│                                                                              │
│  NLP Chat / Ask AI                                                          │
│                                                                              │
│  POST /api/v1/client/chat                                                    │
│  X-Client-Key: mrktplc_ck_xxxxxxxxx                                         │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │
                                   ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                         3. CLIENT GATEWAY                                    │
│                           FastAPI :8001                                       │
│                                                                              │
│  Request received                                                            │
│       │                                                                      │
│       ├── Read X-Client-Key                                                  │
│       │                                                                      │
│       ▼                                                                      │
│  verify_client_credential()                                                 │
│       │                                                                      │
│       ├── Find key in client_credentials                                     │
│       ├── Check is_active = true                                             │
│       └── Resolve client_credential_id                                       │
│                                                                              │
│  Authentication failed?                                                     │
│       │                                                                      │
│       ├── YES ───────────────► 401 Unauthorized                              │
│       │                                                                      │
│       └── NO                                                                  │
│            │                                                                  │
│            ▼                                                                  │
│       Continue                                                                │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │
                                   ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                         4. AUTHORIZATION                                      │
│                                                                              │
│  Check client permissions                                                   │
│                                                                              │
│  client_credentials.scopes                                                   │
│       │                                                                      │
│       ├── tools                                                               │
│       ├── mcps                                                                │
│       └── services                                                            │
│                                                                              │
│  Check MCP access                                                            │
│       │                                                                      │
│       └── client_mcp_access                                                  │
│                                                                              │
│  Is requested operation allowed?                                            │
│       │                                                                      │
│       ├── NO ─────────────────► 403 Forbidden                               │
│       │                                                                      │
│       └── YES                                                                │
│            │                                                                  │
│            ▼                                                                  │
│       Continue                                                                │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │
                                   ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                         5. CREATE CHAT TASK                                   │
│                                                                              │
│  chat_tasks registry                                                         │
│                                                                              │
│  task_id = generated                                                         │
│  owner_id = client_credential_id                                             │
│  status = queued                                                             │
│                                                                              │
│  DURABLE HISTORY (data plane — agent_client.db):                            │
│                                                                              │
│  thread_id = payload.thread_id (existing) or generated (new thread)          │
│       │                                                                      │
│       ▼                                                                      │
│  get_or_create_thread()  →  chat_threads row (ownership-verified)            │
│       │                                                                      │
│       ▼                                                                      │
│  add_message("user")     →  chat_messages row  ← persisted NOW, before the  │
│                               background task even starts                    │
│                                                                              │
│  IMPORTANT:                                                                  │
│  Task is associated with the authenticated client.                           │
│  Another client cannot read this task.                                       │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                    │
                                    │ Immediate HTTP response
                                    ▼
                          ┌──────────────────────┐
                          │ {                    │
                          │   task_id: "abc123", │
                          │   status: "queued",  │
                          │   thread_id: "a1b2"  │
                          │ }                    │
                          └──────────┬───────────┘
                                    │
                                    │ Async processing starts
                                    ▼


================================================================================
                        6. MCP DISCOVERY / CATALOG
================================================================================

┌──────────────────────────────────────────────────────────────────────────────┐
│                     LOAD CLIENT-AVAILABLE MCPs                               │
│                                                                              │
│                    agent_admin.db                                            │
│                         │                                                    │
│                         ▼                                                    │
│                 client_credentials                                           │
│                         │                                                    │
│                         │ client_credential_id                               │
│                         ▼                                                    │
│                    MCP CATALOG                                                │
│                                                                              │
│                     mcp_servers                                               │
│                         │                                                    │
│          ┌──────────────┼───────────────┬────────────────┐                   │
│          ▼              ▼               ▼                ▼                   │
│       Gmail MCP     WhatsApp MCP    Notion MCP      QuickBooks MCP           │
│                                                                              │
│                         │                                                    │
│                         ▼                                                    │
│                 CLIENT ACCESS FILTER                                         │
│                                                                              │
│       client_mcp_access + scopes + MCP status                                │
│                                                                              │
│          ┌──────────────┬──────────────┬──────────────┐                      │
│          │              │              │              │                      │
│          ▼              ▼              ▼              ▼                      │
│       Gmail          WhatsApp       Notion        QuickBooks                 │
│       ENABLED        ENABLED        DISABLED      ENABLED                    │
│          │              │              X              │                      │
│          └──────────────┴──────────────┴──────────────┘                      │
│                         │                                                    │
│                         ▼                                                    │
│                  AVAILABLE MCPs                                              │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │
                                   ▼


================================================================================
                         7. BUILD TOOL MANIFEST
================================================================================

┌──────────────────────────────────────────────────────────────────────────────┐
│                         PUBLIC TOOL MANIFEST                                 │
│                                                                              │
│  Only tools from authorized/enabled MCPs are exposed to LLM.                │
│                                                                              │
│  Gmail MCP                                                                  │
│    ├── Gmail.send_message                                                    │
│    ├── Gmail.search_messages                                                 │
│    └── Gmail.get_message                                                     │
│                                                                              │
│  WhatsApp MCP                                                               │
│    ├── WhatsApp.send_message                                                 │
│    └── WhatsApp.search_messages                                              │
│                                                                              │
│  QuickBooks MCP                                                             │
│    ├── QuickBooks.create_invoice                                             │
│    └── QuickBooks.get_customer                                               │
│                                                                              │
│  Each tool exposes ONLY:                                                    │
│    • name                                                                     │
│    • description                                                              │
│    • input_schema                                                            │
│                                                                              │
│  NEVER expose:                                                              │
│    ✗ API keys                                                                │
│    ✗ OAuth access tokens                                                     │
│    ✗ OAuth refresh tokens                                                    │
│    ✗ encrypted credentials                                                   │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │
                                   │ User Query + Tool Manifest
                                   ▼


================================================================================
                              8. LLM ROUTING
================================================================================

┌──────────────────────────────────────────────────────────────────────────────┐
│                              LLM                                             │
│                                                                              │
│  Gemini / OpenAI / Groq / OpenRouter / Ollama                                │
│                                                                              │
│  INPUT:                                                                      │
│                                                                              │
│  User Query:                                                                 │
│  "Send an email to John saying the meeting is at 5 PM"                       │
│                                                                              │
│  Available Tools:                                                           │
│                                                                              │
│    Gmail.send_message                                                        │
│    Gmail.search_messages                                                     │
│    WhatsApp.send_message                                                     │
│    QuickBooks.create_invoice                                                 │
│                                                                              │
│                         LLM understands intent                               │
│                                  │                                           │
│                                  ▼                                           │
│                         Intent = SEND EMAIL                                  │
│                                  │                                           │
│                                  ▼                                           │
│                         Select Tool                                          │
│                                  │                                           │
│                                  ▼                                           │
│                    Gmail.send_message                                        │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │
                                   │ tool_call
                                   ▼


================================================================================
                         9. TOOL ROUTER / VALIDATOR
================================================================================

┌──────────────────────────────────────────────────────────────────────────────┐
│                           TOOL ROUTER                                        │
│                                                                              │
│  LLM output:                                                                │
│                                                                              │
│  tool_name = Gmail.send_message                                              │
│                                                                              │
│  params =                                                                    │
│  {                                                                           │
│      "to": "John",                                                           │
│      "body": "The meeting is at 5 PM"                                        │
│  }                                                                           │
│                                                                              │
│  VALIDATION                                                                  │
│                                                                              │
│  [1] Normalize tool name                                                    │
│          │                                                                   │
│          ▼                                                                   │
│  [2] Find MCP owning this tool                                               │
│          │                                                                   │
│          ▼                                                                   │
│      Gmail MCP                                                               │
│          │                                                                   │
│          ▼                                                                   │
│  [3] Check MCP is active/enabled                                             │
│          │                                                                   │
│          ▼                                                                   │
│  [4] Check client scope/access                                               │
│          │                                                                   │
│          ▼                                                                   │
│  [5] Validate parameters against input_schema                                │
│          │                                                                   │
│          ▼                                                                   │
│  [6] Load ProviderConnection if required                                     │
│          │                                                                   │
│          ▼                                                                   │
│      EXECUTION APPROVED                                                      │
│                                                                              │
│  Any validation failure? ───────────────► STOP / ERROR                       │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │
                                   ▼


================================================================================
                       10. RESOLVE MCP EXECUTION TYPE
================================================================================

                              SELECTED MCP
                                   │
                                   ▼
                         transport_type ?
                                   │
              ┌────────────────────┼─────────────────────┐
              │                    │                     │
              ▼                    ▼                     ▼
            stdio                  SSE            streamable-HTTP
              │                    │                     │
              └────────────────────┼─────────────────────┘
                                   │
                                   ▼
                          ┌─────────────────┐
                          │  MCP RUNTIME    │
                          └────────┬────────┘
                                   │
                                   │
                         platform_internal ?
                                   │
                                   ▼
                          ┌─────────────────┐
                          │ Provider        │
                          │ Executor        │
                          └────────┬────────┘


================================================================================
                       11A. STDIO / SSE / HTTP MCP
================================================================================

┌──────────────────────────────────────────────────────────────────────────────┐
│                           MCP RUNTIME                                        │
│                                                                              │
│  Session key = (server_id, client_credential_id)                             │
│                                                                              │
│  Session exists?                                                             │
│       │                                                                      │
│       ├── YES ─────────────► Reuse pooled session                            │
│       │                                                                      │
│       └── NO                                                                  │
│            │                                                                  │
│            ▼                                                                  │
│       Create MCP session                                                     │
│                                                                              │
│  Resolve client credentials                                                 │
│       │                                                                      │
│       ▼                                                                      │
│  Decrypt credential                                                         │
│       │                                                                      │
│       ├── stdio → inject environment/files                                  │
│       │                                                                      │
│       └── SSE/HTTP → build auth headers                                     │
│                                                                              │
│  Auth fingerprint changed?                                                   │
│       │                                                                      │
│       └── YES → recreate session                                             │
│                                                                              │
│  Connect MCP                                                                 │
│       │                                                                      │
│       ▼                                                                      │
│  initialize()                                                                │
│       │                                                                      │
│       ▼                                                                      │
│  tools/call                                                                    │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │
                                   ▼
                         ┌───────────────────┐
                         │    MCP SERVER     │
                         │                   │
                         │ Gmail MCP         │
                         │ WhatsApp MCP      │
                         │ QuickBooks MCP    │
                         └─────────┬─────────┘
                                   │
                                   ▼
                            ACTUAL TOOL
                                   │
                                   ▼
                         External Service/API


================================================================================
                    11B. PLATFORM-INTERNAL PROVIDER
================================================================================

                         Selected MCP
                              │
                              │ transport =
                              │ platform_internal
                              ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                         PROVIDER EXECUTOR                                    │
│                                                                              │
│  Load MCPServer.config                                                       │
│                                                                              │
│  • auth_scheme                                                              │
│  • auth                                                                      │
│  • credentials_fields                                                        │
│  • environments                                                              │
│  • tools                                                                     │
│  • HTTP template                                                             │
│                                                                              │
│  Load ProviderConnection                                                      │
│             │                                                                │
│             ▼                                                                │
│       Ensure valid token                                                     │
│             │                                                                │
│       ┌─────┴─────────┐                                                      │
│       │               │                                                      │
│     VALID           EXPIRED                                                  │
│       │               │                                                      │
│       │               ▼                                                      │
│       │         Refresh OAuth token                                          │
│       │               │                                                      │
│       │               ▼                                                      │
│       │         Encrypt + store                                              │
│       │                                                                         │
│       └───────┬───────┘                                                      │
│               ▼                                                              │
│       Render HTTP template                                                   │
│               │                                                              │
│               ▼                                                              │
│       Add authentication                                                     │
│               │                                                              │
│               ▼                                                              │
│          HTTP Request                                                        │
└──────────────────────────────┬───────────────────────────────────────────────┘
                               │
                               ▼
                    ┌────────────────────────┐
                    │   EXTERNAL PROVIDER    │
                    │                        │
                    │ Gmail API              │
                    │ Notion API             │
                    │ WhatsApp Cloud API     │
                    │ Other REST API         │
                    └───────────┬────────────┘
                                │
                                ▼
                              RESULT


================================================================================
                         12. TOOL EXECUTION
================================================================================

                              TOOL
                               │
                               │ arguments
                               ▼
                 ┌─────────────────────────────┐
                 │ Gmail.send_message         │
                 │                             │
                 │ to   = John                 │
                 │ body = Meeting at 5 PM      │
                 └──────────────┬──────────────┘
                                │
                                ▼
                         External Service
                                │
                                ▼
                         Tool execution
                                │
                                ▼
                           Raw Result


================================================================================
                          13. RESULT NORMALIZATION
================================================================================

                            RAW RESULT
                                │
                                ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                         RESULT NORMALIZER                                    │
│                                                                              │
│  Convert MCP / Provider response into common format                         │
│                                                                              │
│  {                                                                           │
│      content: [...],                                                         │
│      structured_content: {...},                                              │
│      isError: false                                                          │
│  }                                                                           │
│                                                                              │
│  Provider transforms may also run here.                                      │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │
                                   │ Normalized tool result
                                   ▼


================================================================================
                           14. RESULT → LLM
================================================================================

┌──────────────────────────────────────────────────────────────────────────────┐
│                              LLM                                             │
│                                                                              │
│  Receives:                                                                  │
│                                                                              │
│  ORIGINAL USER QUERY                                                        │
│       +                                                                      │
│  PREVIOUS TOOL CALL                                                         │
│       +                                                                      │
│  TOOL RESULT                                                                │
│                                                                              │
│  Example:                                                                    │
│                                                                              │
│  Tool: Gmail.send_message                                                    │
│  Result:                                                                     │
│      success = true                                                          │
│      status  = sent                                                          │
│                                                                              │
│  LLM evaluates:                                                             │
│                                                                              │
│       "Was the user's request completed?"                                   │
│                                                                              │
│              ┌───────────────────┴──────────────────┐                        │
│              │                                      │                        │
│        MORE TOOLS REQUIRED                     TASK DONE                     │
│              │                                      │                        │
│              ▼                                      ▼                        │
│        Another tool_call                         Final answer                │
│              │                                      │                        │
│              └───────────────┐                      │                        │
│                              │                      │                        │
│                              ▼                      ▼                        │
│                         TOOL ROUTER          SUMMARIZE/RESPOND               │
│                              │                      │                        │
│                              └──────► LOOP ◄────────┘                        │
│                                                                              │
│  Maximum agent steps = 6                                                     │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │
                                   │ final response
                                   ▼


================================================================================
                          15. FINAL NLP RESPONSE
================================================================================

                    ┌──────────────────────────────┐
                    │        FINAL ANSWER          │
                    │                              │
                    │ "Done! I've sent the email  │
                    │  to John saying the meeting │
                    │  is at 5 PM."                │
                    └──────────────┬───────────────┘
                                   │
                                   ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                           CHAT TASK STORE                                    │
│                                                                              │
│  task_id                                                                    │
│  owner_id                                                                   │
│  status = done                                                              │
│  reply                                                                      │
│  tool_calls                                                                 │
│  tool_results                                                               │
│                                                                              │
│  ON COMPLETION → ALSO PERSISTED (data plane — agent_client.db):             │
│       │                                                                      │
│       ▼                                                                      │
│  add_message("assistant") → chat_messages row (reply + tool_calls +         │
│                              tool_results)                                   │
│  (on exception → add_message("error") with the failure text)                 │
│                                                                              │
│  DURABLE HISTORY ENDPOINTS (owner-scoped):                                   │
│    GET    /api/v1/client/chat/threads                                        │
│    GET    /api/v1/client/chat/history?thread_id=<id>&limit=<n>               │
│    DELETE /api/v1/client/chat/history?thread_id=<id>                         │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │
                                   │ GET /client/chat/{task_id}
                                   │ polling ~500 ms
                                   ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                         CLIENT FRONTEND                                      │
│                                                                              │
│  Receives final task status + reply                                          │
│                                                                              │
│  Displays:                                                                  │
│                                                                              │
│  ✓ Done! I've sent the email to John.                                       │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │
                                   ▼
                                  USER


================================================================================
                       COMPLETE LOOP — MULTI TOOL CASE
================================================================================

 USER
  │
  ▼
 QUERY
  │
  ▼
 AUTH
  │
  ▼
 AUTHORIZATION
  │
  ▼
 CLIENT MCP ACCESS
  │
  ▼
 MCP CATALOG
  │
  ▼
 TOOL MANIFEST
  │
  ▼
 LLM
  │
  │ tool_call #1
  ▼
 TOOL ROUTER
  │
  ▼
 MCP / PROVIDER
  │
  ▼
 TOOL #1
  │
  ▼
 RESULT #1
  │
  ▼
 LLM
  │
  │ Does task need another tool?
  │
  ├──────── YES ───────► TOOL ROUTER
  │                         │
  │                         ▼
  │                      TOOL #2
  │                         │
  │                         ▼
  │                      RESULT #2
  │                         │
  │                         ▼
  │                        LLM
  │                         │
  │                         └────── repeat
  │
  └──────── NO ─────────► FINAL RESPONSE
                              │
                              ▼
                         CHAT TASK DONE
                              │
                              ▼
                         CLIENT FRONTEND
                              │
                              ▼
                             USER


================================================================================
                         SECURITY CHECKPOINTS
================================================================================

  USER QUERY
      │
      ▼
  [1] X-Client-Key
      │
      ▼
  [2] Client Credential Active?
      │
      ▼
  [3] Client Scope Check
      │
      ▼
  [4] MCP Access Check
      │
      ▼
  [5] Tool Exists in Catalog?
      │
      ▼
  [6] Tool Belongs to Allowed MCP?
      │
      ▼
  [7] Input Schema Validation
      │
      ▼
  [8] ProviderConnection Check
      │
      ▼
  [9] OAuth Token Valid?
      │
      ├── NO → Refresh
      │
      └── YES
      │
      ▼
  [10] Execute MCP / Provider Tool
      │
      ▼
  [11] Normalize Result
      │
      ▼
  [12] Return Only Result to LLM
      │
      ▼
  [13] LLM Generates Final Answer


================================================================================
                         CRITICAL ARCHITECTURE RULE
================================================================================

                    ┌────────────────────────────┐
                    │            LLM             │
                    │                            │
                    │  DECIDES:                  │
                    │  "Which available tool?"  │
                    │                            │
                    │  DOES NOT RECEIVE:         │
                    │  ✗ API keys                │
                    │  ✗ OAuth tokens            │
                    │  ✗ Client secrets          │
                    └─────────────┬──────────────┘
                                  │
                                  │ tool_call
                                  ▼
                    ┌────────────────────────────┐
                    │      CLIENT BACKEND        │
                    │                            │
                    │  SECURITY + ORCHESTRATION  │
                    │                            │
                    │  • verify                  │
                    │  • authorize               │
                    │  • resolve MCP             │
                    │  • validate tool            │
                    │  • load credentials         │
                    │  • refresh token            │
                    │  • execute                  │
                    └─────────────┬──────────────┘
                                  │
                                  ▼
                    ┌────────────────────────────┐
                    │     MCP / PROVIDER         │
                    │                            │
                    │     ACTUAL EXECUTION       │
                    └─────────────┬──────────────┘
                                  │
                                  ▼
                    ┌────────────────────────────┐
                    │      TOOL RESULT           │
                    └─────────────┬──────────────┘
                                  │
                                  ▼
                                LLM
                                  │
                                  ▼
                          FINAL NLP RESPONSE
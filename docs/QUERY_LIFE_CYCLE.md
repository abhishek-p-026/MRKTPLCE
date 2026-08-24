# MRKTPLCE — NLP Query Life-Cycle

> `USER → AUTH → MCP DISCOVERY → STAGE-A SELECT → STAGE-B TOOL PICK → EXECUTE → PARAM-REPAIR → CONTINUATION CHECK → RAW RESULT`
>
> This document tracks what the code actually does today, step by step, with the
> files that implement each stage. The planner lives in
> `backend/admin/app/services/nlp/` (`planner.py`, `manifest.py`, `routing.py`,
> `llm_client.py`, `tool_executor.py`, `prompts.py`, `prompt.yaml`).

---

## 0. The one architectural rule

```
┌────────────────────────────┐
│            LLM             │  DECIDES: "which integration(s)? which tool(s)? which params?"
│                            │  DECIDES: "is the request fully satisfied, or are more tools needed?"
│   routing + completion     │
│   engine ONLY              │  NEVER receives: API keys, OAuth tokens, client secrets,
│                            │  decrypted credentials, or internal endpoints.
└──────────────┬─────────────┘  NEVER summarizes / formats tool output for the user.
               │ tool_call(s) + action_check
               ▼
┌────────────────────────────┐
│      CLIENT BACKEND         │  ORCHESTRATION + SECURITY
│  (FastAPI :8001 + admin    │  • verify X-Client-Key
│   nlp planner on :8000)    │  • authorize (scope / MCP access)
│                            │  • resolve MCP, validate tool, coerce params
│                            │  • load + decrypt credentials, refresh tokens
│                            │  • execute (MCP runtime OR provider executor)
│                            │  • hand the RAW tool envelope straight back
└──────────────┬─────────────┘
               ▼
┌────────────────────────────┐
│     MCP / PROVIDER          │  ACTUAL EXECUTION (external service/API)
└──────────────┬─────────────┘
               ▼
          RAW TOOL RESULT  ──► returned to the user UNFORMATTED
```

The LLM is a **routing + completion engine only**. It never answers from its own
knowledge and never renders tool output. The raw MCP/provider envelope
(``{content, structured_content, isError}``) is returned to the user as-is; the
final assistant "reply" is a deterministic one-liner the planner builds itself
(``"Tool executed: <mcp> → <tool>."`` or a numbered list of executed/failed
steps). See §12.

---

## 1. The two-plane data model (read this first)

Every query touches **two databases, two engines, two sessions** — see
`backend/admin/app/core/database.py`:

| Plane | DB file | Engine / session | Owns | Who reads it |
|-------|---------|------------------|------|--------------|
| **Control plane** | `agent_admin.db` | `AsyncSessionLocal` (`get_db`) | `mcp_servers`, `client_credentials`, `users`, `tools`, `third_party_apis` | admin app, planner (MCP catalog, client-cred lookup) |
| **Data plane** | `agent_client.db` | `ClientSessionLocal` (`get_client_db`) | `provider_connections`, `client_mcp_access`, `chat_threads`, `chat_messages` | client gateway, planner (token refresh + history) |

`nlp_chat(db, client_db, cred, message)` receives **both** sessions:
`db` for `MCPServer` reads, `client_db` for `ProviderConnection` reads and token
refresh. This split is why a single `grep <task_id>` in the logs shows the whole
journey across both planes.

---

## 2. USER → CLIENT FRONTEND

```
USER ──natural language──►  CLIENT FRONTEND (Svelte, NLP Chat / Ask AI)
                            │
                            │  POST /api/v1/client/chat
                            │  Header: X-Client-Key: mrktplc_ck_xxxxxxxxx
                            │  Body:    { "message": "...", "thread_id": "..." (optional) }
                            ▼
```

The frontend posts the user's message and (optionally) a `thread_id` to resume an
existing conversation, then polls `GET /client/chat/{task_id}` until `done`.

---

## 3. CLIENT GATEWAY — AUTH

`backend/client/app/gateway/v1/chat.py` · `backend/admin/app/api/deps.py`

```
POST /api/v1/client/chat  (FastAPI :8001)
        │
        ▼
verify_client_credential(X-Client-Key)
        │
        ├── no header ─────────────────► 401 "Missing required header"
        ├── SELECT client_credentials WHERE api_key_raw = <key> AND is_active = true
        └── not found / revoked ─────────► 401 "Invalid or revoked Client API Key"
        │
        ▼  ClientCredential (cred) — the authenticated tenant for this whole flow
```

Auth is a single shared dependency (`verify_client_credential`) used by both the
admin client gateway and the client backend app. The returned `ClientCredential`
is the owner of everything that follows — task, thread, tool calls, results.

---

## 4. CREATE CHAT TASK + PERSIST USER MESSAGE (synchronously, before the task runs)

`backend/client/app/gateway/v1/chat.py` · `chat_history.py` · `chat_tasks.py`

The user message is persisted **now**, on the request's own data-plane session,
so it survives even if the background task never completes.

```
get_or_create_thread(client_db, cred.id, thread_id?, title=message)
        │   existing thread_id must belong to cred.id — foreign id → 404 (tenant isolation)
        ▼
add_message(client_db, cred.id, thread_id, "user", message)   ◄── persisted NOW
        │
        ▼
trace_id = uuid4().hex          (== task_id == log correlation key for the whole flow)
        │
        ▼
submit_chat_task(_run, owner_id=cred.id, trace_id)   ◄── in-memory registry, 600s TTL
        │
        ▼
HTTP 200 immediately ──► { "task_id", "status": "queued", "thread_id" }
```

The background coroutine `_run` opens its **own** pair of sessions
(`AsyncSessionLocal()` + `ClientSessionLocal()`), calls `nlp_chat(...)`, and on
return writes the assistant message (or, on exception, an `"error"` message).
The in-memory task registry (`chat_tasks.py`) is only for polling — the durable
record is the data-plane `chat_threads` / `chat_messages`.

---

## 5. NLP PLANNER — `nlp_chat(db, client_db, cred, message, trace_id)`

`backend/admin/app/services/nlp/planner.py`

This is the heart of the flow. It is a **multi-stage planner** (not the old
single LLM route). It always ends by returning the **raw** tool envelope(s) —
no LLM summarization.

```
nlp_chat start  task=<id> client=<name> message="..."
        │
        ▼
[6] MCP DISCOVERY  ─ _load_active_mcps_partitioned(db, client_db, cred, query=message)
        │
        ▼
[7] STAGE A  ─ integration selector  (skipped when ≤2 integrations connected)
        │
        ▼
[8] STAGE B  ─ per-integration tool selection (parallel, one LLM call per MCP)
        │     ├── (fallback) LEGACY COMBINED ROUTE when a selector fails / all pickers empty
        ▼
[9] EXECUTION LOOP  ─ resolve → execute → (param-repair once) → record step
        │              └── CONTINUATION PASS: action_check completion checker → more calls?
        ▼
[12] build deterministic reply + return raw tool results
```

---

## 6. MCP DISCOVERY / CATALOG (partition connected vs unconnected)

`backend/admin/app/services/nlp/manifest.py` → `_load_active_mcps_partitioned`

```
agent_admin.db ── SELECT mcp_servers WHERE status='active'
        │
        ▼  relevance-rank against the query tokens (name/provider/tool-names ×3, prose ×1)
        │  keep top-5 scoring >0 …
        │  … but NEVER drop an integration the USER explicitly named
        │      (_identity_in_text: camelCase-aware token match — 'notionApi' ↔ 'notion')
        ▼
agent_client.db ── client_mcp_access.get_mcp_access(client_db, cred.id, mcp.id)  per MCP
        │
        ├── access row exists ──► CONNECTED   (ready to use)
        └── no access row ──────► UNCONNECTED (platform has it, tenant isn't linked)
```

Returns `{"connected": [...], "unconnected": [...]}`. The connected list is
what the planner routes against; the unconnected list powers the
`suggested_connection` UX ("you need to connect your Notion account").

`_tool_catalog_for(mcp)` produces the public tool catalog
`[{name, description, input_schema}, ...]`:
- `platform_internal` → built from `MCPServer.config` via `provider_config`
- `stdio` / `sse` / `websocket` → `mcp.capabilities["tools"]`

`orchestration_metadata` (`agent_persona`, `routing_rules`,
`supported_capabilities`) travels with every integration and is shown to the LLM
in both the stage-A index and the system prompt so the model adopts the right
persona and obeys per-integration routing rules.

---

## 7. STAGE A — INTEGRATION SELECTOR (cheap, compact)

`planner.py` (`_MCP_SELECT_MIN_MCPS = 3`) · `manifest.py` (`_build_mcp_index`)

Shipping every connected integration's full tool schemas is ~136 KB and caused
60–120s provider stalls. Stage A first decides **which integrations matter**
using a few-KB index, then Stage B pulls only their tool manifests.

```
len(connected) < 3 ?  ──── YES ──► skip Stage A; route against ALL connected
        │ NO
        ▼
_build_mcp_index(mcps)  ─ one entry per integration, NO tool schemas:
        {mcp_id, name, provider, description, capabilities, tools_count, tools:[first 40 names]}
        │
        ▼
_llm_json([mcp_select_prompt(index), user message])   ◄── render_mcp_select_prompt (prompt.yaml)
        │  "pick every integration whose capabilities match any distinct action"
        │   respond ONLY {"selected_mcp_ids": [...]}
        ▼
selected = selected_mcp_ids ∩ valid_ids
        │
        ├── DETERMINISTIC FORCE-INCLUDE: if the user's message explicitly names a
        │   connected integration the selector dropped, add it anyway.
        │   (the user's own words outrank the selector — live 'create a notion page' case)
        ▼
routing_mcps    = selected          (Stage B manifest scope)
resolvable_mcps = ALL connected      (a continuation pass may still target an omitted one)
```

Failure is non-fatal: if the selector LLM call raises `ChatError`, the planner
falls back to **all connected integrations** — never worse than single-stage
routing (`mcp_select_failed` is logged).

---

## 8. STAGE B — PER-INTEGRATION TOOL SELECTION (parallel)

`planner.py` (`_pick_tools_for`, `_pack_tools_context`, `_rel_scorer_factory`) ·
`prompt.yaml` (`tool_select_prompt`)

One **small** LLM call per selected integration, run concurrently with
`asyncio.gather`. Structurally prevents the dropped-intent failure of one
combined mega-prompt.

```
for each selected MCP, in parallel:
    │
    ├── _tool_catalog_for(mcp)  → all tools
    ├── relevance-rank tools against the user's message
    │     (exact name-word ×6/×2 IDF-gated, name-substring ×4, integration-mention ×3, prose ×1 capped)
    ├── _pack_tools_context(ranked, budget=9000 chars)
    │     full-schema entries that fit (oversize → _slim_schema: name+type+required skeleton)
    │     + name/description stubs for the rest → downstream always gets VALID JSON
    ▼
    _llm_json([tool_select_prompt(mcp.name, mcp.id, tools_json, message, others_json), message])
        │   "choose tool(s) for THIS integration; copy params EXACTLY from input_schema"
        │    respond ONLY {"tool_calls": [{"tool_name","params"}, ...]}  or [] if none
        ▼
    _normalize_tool_calls(...) → [{mcp_id, mcp_name, tool_name, params}, ...]
        │   (generic recursive extractor; tolerates every Gemini/OpenAI output shape —
        │    tool_call/tool_calls array, function/arguments, qualified "mcp:tool", …)
        ▼
planned_calls += picks
```

- Each integration may pick **multiple** tools (multi-intent within one MCP).
- An integration returning `[]` is recorded as `skipped` (not an error).
- A picker raising an exception is recorded in `selection_failed_mcps` and
  triggers the legacy fallback (§8b).

### 8b. LEGACY COMBINED ROUTE — safety net

`planner.py` (`_build_manifest`, `render_system_prompt`) · `prompt.yaml` (`system_prompt`)

Runs when (a) **any** per-integration selector failed, or (b) **all** selectors
returned empty (greetings / truly unrelated requests).

```
manifest = _build_manifest(routing_mcps)
        │   tool names that collide across integrations (Gmail.send_message vs
        │   WhatsApp.send_message) are prefixed so the LLM can disambiguate.
        ▼
_llm_json([render_system_prompt(manifest_blob, unconnected_str), message])
        │   full system prompt: connected manifest + unconnected integrations +
        │   orchestration_metadata + naming/param/WhatsApp-number rules.
        │   may emit tool_call (single) OR tool_calls (array).
        ▼
calls = _normalize_tool_calls(route)
        │
        ├── no calls ──► return early: reply = route.reason, suggested_connection = route.suggested_connection
        └── planned_calls = calls
```

If `manifest` is empty **and** there are no unconnected integrations, the
planner returns `"No active MCP integrations are available…"` immediately
(status `no_available_mcps`).

---

## 9. EXECUTION LOOP — resolve → execute → repair → continue

`planner.py` (`_execute_single_call`, `_finish_single_call`) · `routing.py`
(`_coerce_params_to_schema`) · `manifest.py` (`_resolve_tool_name`)

```
pending_calls = planned_calls
passes_used   = 0
while pending_calls and passes_used < _MAX_ROUTE_PASSES(=3):
    passes_used += 1
    for each call in pending_calls:
        │
        ▼  _execute_single_call — resolves + executes ONE call, NON-FATAL:
        │
        ├── resolve mcp_id (or by mcp_name match; else by which MCP exposes the tool)
        │   ├── no MCP found ──► step_failed {status:"no_mcp"}  (chain continues)
        │   └── _resolve_tool_name(mcp, tool_name)
        │       exact match wins; else normalized-token match
        │       (strips api- prefix, path params, _id; singularizes; verb-maps create→post).
        │       UNIQUE match → corrected (LLM name drift like
        │       API-patch-blocks-block_id-children → API-patch-block-children).
        │       AMBIGUOUS / no match → step_failed {status:"tool_unavailable",
        │       avail:[real names]}  (chain continues)
        │
        ▼  _finish_single_call:
        ├── _coerce_params_to_schema(params, input_schema)
        │   schema says string but model gave list/dict → JSON-encode it
        │   (e.g. Excalidraw 'elements' as a JSON-array string)
        ├── _execute_tool(client_db, mcp, cred, tool_name, params)   ◄── §10/§11
        ├── if _looks_like_param_error(result):    (isError OR text markers:
        │       ZodError / invalid criteria / status code 400 / validation_error …)
        │   ONE repair round-trip:
        │     _llm_json(repair_msgs) with real input_schema + server error
        │     ├── {"unrepairable": true, reason} → keep original error result
        │     └── corrected params → _coerce → re-execute ONCE
        ▼
    record: executed_calls / raw_results / flow_steps  (or a failed step)

    if passes_used >= 3: break

    ── CONTINUATION PASS (completion checker) ──────────────────────────
    _llm_json([
      system: "You coordinate tool calls across connected integrations…"
              + schema'd tools (round-robin across ALL resolvable MCPs, planned
                & executed tools forced in) + brief stubs,
      user:   original request + steps executed so far (args + result)
              + originally planned calls + action_check instructions
    ])
        │   output: {"action_check":[{"action","status":"met"|"missing","evidence"}],
        │            "tool_calls":[missing calls, if any]}
        ▼
    done-guard: if model says {"done": true} while its own checklist has a
       "missing" action → override done=false and run the missing calls.
        │
        ├── done / no calls / not a dict ──► break (request satisfied)
        └── next_calls = _normalize_tool_calls(decision) → pending_calls = next_calls
```

Key semantics:
- **Partial failure:** a failed step is recorded (✘ in the flow line, ❌ in the
  reply) but does **not** abort the remaining calls in the same pass. Only when
  *nothing* succeeded does the planner surface the first failure as the reply.
- **Continuation can reach omitted integrations:** a pass may target an MCP that
  Stage A dropped, because resolution uses `resolvable_mcps` (all connected), not
  the routing subset.
- **Dependent chaining:** later passes can consume values produced by earlier
  passes (search→create), because the checker sees the prior steps' results.
- Cap: `_MAX_ROUTE_PASSES = 3` — initial route + up to 2 continuation passes.

---

## 10. RESOLVE MCP EXECUTION TYPE

`tool_executor.py` (`_execute_tool`) · `mcp.py` (`MCPTransportType`)

```
SELECTED MCP
     │
     ▼
mcp.transport_type ?
     │
     ├── platform_internal ──► §11B  PROVIDER EXECUTOR (httpx REST call)
     │
     └── stdio | sse | websocket ──► §11A  MCP RUNTIME (official mcp SDK)
                                   (websocket tag = modern streamable-HTTP server)
```

Both paths need a `ProviderConnection` (data plane) when the server declares
`credentials_fields`, and both refresh OAuth tokens transparently. The result in
both cases is the common envelope `{content, structured_content, isError}`.

---

## 11A. STDIO / SSE / STREAMABLE-HTTP — MCP RUNTIME

`backend/admin/app/services/mcp_runtime/` (`__init__.py`, `pool.py`, `catalog.py`, `stdio.py`, `sse.py`)

```
mcp_runtime.call_tool(mcp, tool_name, params, conn=conn)
        │
        ▼
_load connection (if server has credentials_fields): client_db → ProviderConnection
        │   not connected ──► {isError: true, error: "Provider not connected"}
        ▼
provider_auth.ensure_valid_token_for_server(conn, client_db, mcp)
        │   expired ──► refresh; ReconnectRequired ──► {isError, error}
        ▼
POOLED SESSION  (key = (server_id, client_credential_id) — never shared across tenants)
        │
        ├── exists & auth-fingerprint unchanged ──► reuse  (~50ms)
        └── else ──► create: spawn transport + ClientSession inside a single owner task
                     │
                     ├── stdio   → spawn process; sanitize env (strip VIRTUAL_ENV/UV_*);
                     │            inject decrypted creds as env vars / materialized files
                     ├── sse     → open stream; build auth headers from decrypted creds
                     └── streamable-HTTP → open HTTP transport; auth headers
                     │
                     ▼
                initialize()  then  tools/call
        │
        ▼
raw envelope  {content, structured_content, isError}
        │   on transport error ──► read child stderr (npm 404, missing cred…),
        │                          evict pooled session, raise MCPRuntimeError
        ▼
        │   auth-fingerprint (sha256 of headers+env+cred-files) changes on token
        │   refresh → pooled session is recreated so it never runs stale.
```

Sessions live in `_POOL` keyed by `(server_id, client_credential_id)` (0 for the
auth-less / admin case). Broken sessions are torn down and rebuilt lazily.

---

## 11B. PLATFORM-INTERNAL — PROVIDER EXECUTOR

`backend/admin/app/services/provider_executor.py` · `provider_config.py` · `provider_auth.py`

```
provider_executor.execute_provider_tool(mcp, tool_name, params, conn)
        │
        ▼
load ProviderConnection (client_db) — must be is_connected
        │   not connected ──► {isError: true}
        ▼
config = provider_config.load_provider_config(mcp)
        │   auth_scheme: oauth2_auth_code | api_key | none
        ▼
render_http(tool, params, conn, config)  → {method, url, headers, params, json_body}
        │   (template + substitution + extra_query merge; provider-agnostic, no name branching)
        ▼
apply auth per auth_scheme:
   oauth2_auth_code → Authorization: Bearer <decrypted access_token>
   api_key          → <header_name>: <header_prefix><decrypted key>
   none             → (nothing)
        │
        ├── (requires_redirect) ensure_valid_token(conn, client_db, config) first
        ▼
httpx.request(method, url, headers, params, json)
        │
        ├── 401 (oauth2) ──► raise TokenExpiredError
        │       │
        │       ▼  planner retries once:
        │   provider_auth.refresh_tokens(conn, client_db, config)
        │       (stores new access + refresh tokens; ReconnectRequired → user must re-auth)
        │       │
        │       ▼
        │   execute_provider_tool(...) again
        │
        ▼
optional provider transform (e.g. Gmail message part → text)
        │
        ▼
raw envelope  {content, structured_content, isError}
```

---

## 12. RESULT HANDLING — RAW, NOT SUMMARIZED

`planner.py` (tail of `nlp_chat`)

The planner does **not** send tool output back to the LLM to summarize, extract,
or render. The LLM only sees prior results inside the **continuation checker**
(§9) to decide whether more tools are needed — never to produce the user-facing
text. The user-facing reply is a deterministic string the planner builds:

| Outcome | `reply` | `tool_calls` / `tool_results` |
|---|---|---|
| no tool applied | LLM's `reason` (or default) | `[]` / `[]` |
| no available MCPs | fixed "No active MCP integrations…" | `[]` / `[]` |
| exactly 1 success, no failures | `Tool executed: <mcp> → <tool>.` | 1 / 1 |
| multiple and/or failures | `Executed N tools:` + numbered `✓ <mcp>.<tool>` / `❌ <mcp>.<tool> — <reason>` | executed only / executed only |

`tool_call` / `tool_result` are single-item conveniences when exactly one tool
ran; otherwise the full arrays (`tool_calls` / `tool_results`). The **raw** tool
envelopes are in `tool_results` as JSON strings — the frontend renders them.

---

## 13. FINAL PERSISTENCE + POLLING

`backend/client/app/gateway/v1/chat.py` · `chat_history.py` · `chat_tasks.py`

```
background _run() completes
        │
        ├── on success ──► add_message(client_db, cred.id, thread_id, "assistant",
        │                                reply, tool_calls, tool_results, suggested_connection)
        └── on exception ─► add_message(client_db, cred.id, thread_id, "error", str(exc))
        │
        ▼  in-memory ChatTask.status = done | error  (TTL 600s)
        │
        ▼
CLIENT FRONTEND polls  GET /api/v1/client/chat/{task_id}   (~500 ms)
        │   owner_id checked — another tenant's task_id → 404
        ▼
{ task_id, status, reply, tool_calls, tool_results, tool_call, tool_result,
  suggested_connection, error }
        │
        ▼
displays the reply + renders raw tool_results
```

Durable history endpoints (all owner-scoped, data plane):

```
GET    /api/v1/client/chat/threads                 list this tenant's threads
GET    /api/v1/client/chat/history?thread_id=&limit=   read a thread (oldest-first)
DELETE /api/v1/client/chat/history?thread_id=      delete a thread + its messages
```

---

## 14. COMPLETE LOOP — MULTI-TOOL / MULTI-MCP CASE

```
USER ─► QUERY ─► AUTH ─► TASK + USER MESSAGE PERSISTED
        │
        ▼
[6] MCP DISCOVERY (connected / unconnected partition)
        │
        ▼
[7] STAGE A  integration selector ──► routing_mcps (selected)  +  resolvable_mcps (all connected)
        │   (skipped if ≤2 connected; force-includes user-named integrations)
        ▼
[8] STAGE B  parallel per-MCP tool pick  ──► planned_calls[]
        │   (fallback: legacy combined route if a selector fails / all empty)
        ▼
[9] EXECUTION LOOP  (≤3 passes)
        │
        ├── pass 1: resolve+execute every call → results
        │     ├── param rejected? ──► ONE repair round-trip ──► re-execute
        │     └── step failed?    ──► record ✘, continue remaining (partial failure)
        │
        ├── CONTINUATION CHECK: action_check per distinct action (met / missing)
        │     ├── all met ──► done
        │     └── missing ──► next_calls (may target an omitted MCP; may use prior results)
        │
        └── repeat (pass 2, pass 3 …)
        │
        ▼
[12] build deterministic reply + RAW tool results
        │
        ▼
[13] persist assistant message ─► poll ─► frontend ─► USER
```

---

## 15. TRACE LOGGING — one `grep <task_id>` shows the whole journey

Every log line in the flow carries `task=<trace_id>` (= the HTTP `task_id`), so
`docker compose logs client_backend | grep <task_id>` reconstructs the entire
query: input → planner inputs → LLM route (model + ms) → MCP resolve/execute
(mcp + tool + ms) → final structured summary.

The single summary line emitted at the end of each turn (`_emit_flow`) chains the
whole journey on ONE line — even a multi-tool query:

```
flow task=abc123 → llm=gemini/gemini-3.7-flash [route 842ms]
     → mcp=QuickBooks(1).search_invoices [exec 1203ms]
     → mcp=QuickBooks(1).search_customers [exec 612ms] (2 tools)
     → done [total 2901ms] status=tool_executed
```

Per-stage log markers you can grep for:

```
nlp_chat start               input
nlp_chat mcp_select          stage A selection (ids)
nlp_chat mcp_select_force_include   user-named integration rescued
nlp_chat mcp_select_failed   stage A error → fall back to all connected
nlp_chat tool_pick           per-MCP stage-B pick (count, detailed/brief)
nlp_chat legacy_route_fallback   fell back to the combined route
nlp_chat inputs              planner inputs summary
nlp_chat llm_route           legacy route raw output + ms
nlp_chat no_tool / no_available_mcps   no tool applies
nlp_chat resolve             mcp(id).tool + coerced params
nlp_chat tool_corrected      fuzzy name resolution corrected a hallucination
nlp_chat param_error         server rejected args
nlp_chat repair / repair_unrepairable   param-repair outcome
nlp_chat step                executed step (params, ms, result)
nlp_chat step_failed         non-fatal step failure (continues)
nlp_chat action_check        continuation pass (checked / missing)
nlp_chat continuation        → N more call(s)
flow task=…                  one-line whole-journey summary (see above)
```

Statuses on the `flow` line: `tool_executed` · `partial_failure` (≥1 step
failed) · `no_tool` · `no_available_mcps` · `route_failed`.

---

## 16. SECURITY CHECKPOINTS (in order)

```
[1]  X-Client-Key header present           ── 401 if missing
[2]  ClientCredential active & valid       ── 401 if revoked/unknown
[3]  thread_id belongs to this tenant      ── 404 if foreign (tenant isolation)
[4]  MCP access row (client_mcp_access)    ── unconnected → suggested_connection, never executed
[5]  Stage A only routes CONNECTED MCPs    ── resolvable set is also only connected MCPs
[6]  Tool exists in the resolved MCP       ── tool_unavailable surfaces real names (no guess)
[7]  Params coerced to input_schema        ── type mismatches JSON-encoded
[8]  ProviderConnection present & connected ── "Provider not connected" otherwise
[9]  OAuth token valid / refreshed once    ── ReconnectRequired → user re-auths
[10] Execute via MCP runtime OR provider executor
[11] Raw envelope returned to user only    ── LLM never sees credentials/tokens
```

Throughout, the LLM receives only: tool `name` / `description` /
`input_schema`, integration `orchestration_metadata`, and (in the continuation
checker) prior step *results* — never API keys, OAuth tokens, encrypted
credentials, or internal endpoints. Credentials are decrypted only inside the
backend, at execution time, to build the auth header/env for the actual call.

---

# 17. END-TO-END FLOW — ONE ASCII DIAGRAM (multi-intent query)

A single, complete view: from the client's multi-intent query, through auth,
the two-plane DBs, the multi-stage planner (Stage A → Stage B → execution loop
with param-repair + continuation checker), the MCP runtime vs provider
executor, the external services, and back to the raw result + reply. Tech
stack and security are annotated inline at the point they apply.

> **Example multi-intent query** (3 distinct actions → 3 MCPs → dependent
> chain): *"how many total pending invoices I have — list all — and create a
> notion page under 'test marketplace' save there and send a summary message
> to abhishekkumar88109@gmail.com"*
>
> Connected: **QuickBooks** (platform_internal, mcp_id 1) · **notionApi**
> (stdio, mcp_id 2) · **Gmail** (platform_internal, mcp_id 4).

```text
╔══════════════════════════════════════════════════════════════════════════════════════╗
║  TECH STACK: Svelte (Chat UI) · FastAPI:8001 (gateway) · FastAPI:8000 (admin/planner)║
║  SQLAlchemy async + aiosqlite (two engines) · httpx · mcp SDK · Fernet (cryptography) ║
║  LLM = OpenAI-compatible (gemini/openai/groq/openrouter/ollama/azure) via LLM_PROVIDER║
╚══════════════════════════════════════════════════════════════════════════════════════╝

  ┌─────────────────────────────────────────────────────────────────────────────────┐
  │ 1. USER (Svelte Chat UI)                                                          │
  │    Query: "how many total pending invoices I have — list all — and create a      │
  │    notion page under 'test marketplace' save there and send a summary message     │
  │    to abhishekkumar88109@gmail.com"                                              │
  │    3 DISTINCT ACTIONS → A: list/count invoices  B: create Notion page  C: email  │
  └───────────────────────────────────┬─────────────────────────────────────────────┘
                                       │  POST /api/v1/client/chat
                                       │  Header: X-Client-Key: mrktplc_ck_xxxxx
                                       │  Body: { message, thread_id? }
                                       ▼
  ┌─────────────────────────────────────────────────────────────────────────────────┐
  │ 2. CLIENT GATEWAY  (FastAPI :8001)   [SEC: auth checkpoint #1–#2]                 │
  │    verify_client_credential(X-Client-Key)                                         │
  │      ├─ missing header / inactive key / unknown key ─► 401 Unauthorized            │
  │      └─ ClientCredential (cred) = the tenant for the WHOLE flow                   │
  └───────────────────────────────────┬─────────────────────────────────────────────┘
                                       │  [SEC: tenant isolation — everything scoped
                                       │   to cred.id from here on]
                                       ▼
  ┌─────────────────────────────────────────────────────────────────────────────────┐
  │ 3. CREATE TASK + PERSIST USER MESSAGE  (synchronous, before the bg task)           │
  │    DATA PLANE (agent_client.db):                                                  │
  │      get_or_create_thread(client_db, cred.id, thread_id?, title=msg)             │
  │        └─ foreign thread_id ─► 404 (never reuse another tenant's thread)           │
  │      add_message(client_db, cred.id, thread_id, "user", message) ◄── saved NOW    │
  │    trace_id = uuid4().hex  (== task_id == log correlation key for the flow)        │
  │    submit_chat_task(_run, owner_id=cred.id, trace_id)  ◄── in-memory, 600s TTL     │
  │    ──► HTTP 200 immediately: { task_id, status:"queued", thread_id }               │
  └───────────────────────────────────┬─────────────────────────────────────────────┘
                                       │  background _run() opens BOTH DB sessions
                                       │  AsyncSessionLocal (control) + ClientSessionLocal (data)
                                       ▼
  ┌─────────────────────────────────────────────────────────────────────────────────┐
  │ 4. NLP PLANNER  nlp_chat(db, client_db, cred, message, trace_id)  (admin :8000)    │
  │    nlp_chat start task=9f3a7c client=acme-corp message="how many pending invoices…│
  └───────────────────────────────────┬─────────────────────────────────────────────┘
                                       ▼
  ┌─────────────────────────────────────────────────────────────────────────────────┐
  │ 5. MCP DISCOVERY / CATALOG  _load_active_mcps_partitioned  [SEC #3–#4]             │
  │    CONTROL PLANE (agent_admin.db): SELECT mcp_servers WHERE status='active'        │
  │      ├─ relevance-rank vs query (name/provider/tool-names ×3, prose ×1)            │
  │      └─ identity net: NEVER drop an MCP the user named ('notion' ↔ notionApi)     │
  │    DATA PLANE (agent_client.db): client_mcp_access.get_mcp_access(cred.id, mcp.id) │
  │      ├─ access row ─► CONNECTED   (ready)                                          │
  │      └─ no row    ─► UNCONNECTED (→ suggested_connection, NEVER executed)          │
  │    connected = [QuickBooks(1), notionApi(2), Gmail(4)]   ← 3 connected ⇒ Stage A   │
  └───────────────────────────────────┬─────────────────────────────────────────────┘
                                       ▼
  ┌─────────────────────────────────────────────────────────────────────────────────┐
  │ 6. STAGE A — HOW AN MCP IS SELECTED  (runs only when ≥3 connected)                 │
  │    GOAL: decide WHICH integrations matter — NOT which tools (that is Stage B).     │
  │    THREE layers, cheapest first, so the LLM never ships ~136 KB of schemas:        │
  │                                                                                    │
  │  [Layer 0 — deterministic pre-filter, done in §5 discovery]                        │
  │     _score_mcp vs query tokens: name/provider/tool-NAMES ×3, descriptions ×1.       │
  │     keep top-5 scoring >0; identity net _identity_in_text NEVER drops an MCP the    │
  │     user named ('notion' ↔ notionApi via camelCase token split, ≥4-char tokens).   │
  │                                                                                    │
  │  [Layer 1 — ONE cheap LLM call over a SCHEMA-LESS index]                            │
  │     _build_mcp_index(mcps) → per MCP, a few KB total (NOT ~136 KB):                 │
  │       {mcp_id, name, provider, description[:140],                                  │
  │        capabilities: supported_capabilities[:220],                                 │
  │        tools_count, tools: first 40 NAMES only                                     │
  │         (big catalogs grouped 5/family so the first 40 don't stop mid-family)}     │
  │     LLM #1: render_mcp_select_prompt(index) + msg → {"selected_mcp_ids":[...]}      │
  │     prompt rules: a request may need MULTIPLE integrations — select EVERY one       │
  │     whose capabilities match ANY distinct action; when unsure INCLUDE; return an   │
  │     empty list ONLY when the request clearly needs no tool at all.                  │
  │                                                                                    │
  │  [Layer 2 — deterministic safety net on the LLM output]                              │
  │     selected_mcp_ids ∩ valid_ids;                                                   │
  │     force-include: any connected MCP the user explicitly named that the selector   │
  │       dropped (the user's words outrank the selector — live 'create a notion       │
  │       page' bug where narrow auto-capabilities made it skip notionApi);            │
  │     on ChatError → fall back to ALL connected (never worse than single-stage).     │
  │                                                                                    │
  │  outputs:  routing_mcps    = selected     (Stage-B manifest scope)                │
  │            resolvable_mcps = ALL connected (a continuation pass may still target    │
  │                              an MCP Stage A omitted — e.g. Notion dropped here)     │
  │  here: 3 connected ⇒ Stage A runs ⇒ selected = [1, 2, 4]  (QB + notionApi + Gmail) │
  └───────────────────────────────────┬─────────────────────────────────────────────┘
                                       ▼
  ┌─────────────────────────────────────────────────────────────────────────────────┐
  │ 7. STAGE B — HOW TOOLS ARE SELECTED  (incl. MULTIPLE tools from ONE MCP)            │
  │    For EACH MCP in routing_mcps, run _pick_tools_for(mcp) in PARALLEL (gather):     │
  │                                                                                    │
  │  (a) all_tools = _tool_catalog_for(mcp)   (e.g. QuickBooks = 142 tools / ~104 KB)   │
  │      ⚠ the MCP is PASSIVE here — it only EXPOSES its catalog. The PLANNER scores   │
  │        and ranks the tools; the LLM only picks from that ranked subset.            │
  │  (b) RELEVANCE-RANK every tool vs the message  (_rel_scorer_factory(message, pool)):│
  │      1. tokenize the message: words ≥3 chars, minus _SCORE_STOPWORDS (the/and/for…)  │
  │      2. for EACH tool, sum a score over the query tokens:                          │
  │           • token == a WORD of the tool name (normalized) → ×6                     │
  │             IDF-gate: if that word is generic in THIS pool (appears in >max(2,30%)  │
  │             of tool names — e.g. 'list'/'get' across many tools) → ×2 only; stops   │
  │             generic verbs from outranking distinctive ones                         │
  │           • token is a SUBSTRING of the name but not a whole word → ×min(4, weight)│
  │           • token in the integration identity (_mcp = name+provider) → ×3          │
  │           • token in the tool description → ×1, CAPPED at 5 hits                    │
  │           (plurals normalized 'invoices'→'invoice'; stopwords counted for PARAMS    │
  │            but NOT for scoring, so verbose boilerplate can't farm points)          │
  │      3. sort tools by score DESC, stable (catalog order on ties).                 │
  │                                                                                    │
  │      WORKED EXAMPLE — msg "list all customers and invoices"  (all/and = stopwords)  │
  │        query tokens = {list, customer, invoice}   against the QuickBooks pool:      │
  │          search_customers : 'customer' name-word +6 · 'list' desc +1 ⇒ 7  → TOP     │
  │          search_invoices  : 'invoice'  name-word +6 · 'list' desc +1 ⇒ 7  → TOP     │
  │          create_invoice  : 'invoice' name-word +6 · no list/customer   ⇒ 6          │
  │          get_customer    : 'customer' name-word +6 · no list/invoice    ⇒ 6          │
  │        ⇒ search_customers AND search_invoices both rank at the top → both get FULL  │
  │          schemas in step (c). The LLM sees them FIRST and (prompt allows multiple) │
  │          picks BOTH → the multi-tool-from-one-MCP result in §★ below.              │
  │  (c) _pack_tools_context(ranked, budget=9000 chars) — THE RANK IS THE FILTER:      │
  │        greedily fill the budget top-ranked first: full-schema entries that fit;    │
  │        oversize → _slim_schema (name+type+required skeleton, ~10% bytes — the       │
  │        QuickBooks/Notion mega-schemas); the leftover tools → name+desc STUBS       │
  │        (the "other_tools" list in (d)). So a tool's RANK decides whether the LLM   │
  │        gets its schema (can copy exact params) or just its name (discoverable).    │
  │        Downstream ALWAYS receives valid JSON.                                      │
  │  (d) LLM #2..#N: render_tool_select_prompt(mcp.name, mcp.id, tools_json, msg,      │
  │        other_tools_json) → {"tool_calls":[{"tool_name","params"}, ...]}             │
  │        prompt EXPLICITLY allows MULTIPLE tools per integration:                    │
  │          "Multiple tools are allowed if the request needs them; keep the order."   │
  │        verbs decide DIRECTION: send/message/email ⇒ SEND/DELIVER tool (never a     │
  │          search/read); find/show/list ⇒ search/read/get tool.                     │
  │        WRITE/SAVE into something created ⇒ populate the content param             │
  │          (children/body/blocks/text) — never an empty artifact.                    │
  │        empty params forbidden; every REQUIRED schema property must be present;     │
  │          a "criteria" object/array must be populated meaningfully.                 │
  │        other_tools = this MCP's remaining tools WITHOUT schemas; may pick one with │
  │          minimal sensible params (platform will validate + repair).               │
  │        no tool here serves the request ⇒ {"tool_calls": []}.                       │
  │  (e) _normalize_tool_calls(res) — recursive, shape-agnostic; extracts ALL calls     │
  │        (not just the first); each stamped with mcp_id + mcp_name.                  │
  │                                                                                    │
  │  ★ MULTI-TOOL PER MCP: ONE picker CAN return several tool_calls for its OWN MCP.  │
  │     e.g. "list all customers and invoices" → the QuickBooks picker returns BOTH:   │
  │        search_customers {count:true}   AND   search_invoices {status:"pending"}    │
  │     both with mcp_id=1 (covered by test_flow_emits_multi_tool_same_mcp — flow line  │
  │     shows  → mcp=QuickBooks(1).search_customers → mcp=QuickBooks(1).search_invoices).│
  │     The actions then run as separate steps in the execution loop (§8), each with    │
  │     its own resolve/execute/repair — partial failure on one does NOT abort the other.│
  │                                                                                    │
  │  THIS QUERY's Stage-B picks (1 per MCP here; Notion/Gmail add more in pass 2):    │
  │     QuickBooks(1) ─► search_invoices  {params:{criteria:[{field:"Balance",value:"0",operator:">"}]}}│
  │     notionApi(2)  ─► API-post-search {query:"test marketplace"}                    │
  │     Gmail(4)      ─► send_message    {to:"abhishekkumar88109@gmail.com", body:""}   │
  │                                                                                    │
  │  planned_calls = concat of all picks (≥3 here).                                    │
  │  if a picker raised OR ALL pickers returned empty (greetings) → §7b LEGACY ROUTE.  │
  └───────────────────────────────────┬─────────────────────────────────────────────┘
                                       ▼
  ┌─────────────────────────────────────────────────────────────────────────────────┐
  │ 8. EXECUTION LOOP  (≤ _MAX_ROUTE_PASSES = 3)   [SEC #5–#9]                          │
  │                                                                                    │
  │  ┌── PASS 1 ── execute every planned call (NON-FATAL: a failed step doesn't abort) │
  │  │  for each call: _execute_single_call                                           │
  │  │     ├─ resolve MCP by mcp_id/name/which-MCP-exposes-tool; none ─► step_failed    │
  │  │     ├─ _resolve_tool_name (exact / unique normalized match; ambiguous ─► no guess)│
  │  │     ├─ _coerce_params_to_schema (schema says string, model gave list/dict → JSON-encode)│
  │  │     ├─ _execute_tool  (§9 MCP runtime OR §10 provider executor)                │
  │  │     └─ if _looks_like_param_error(result): ONE repair round-trip                │
  │  │           LLM: schema + server error → corrected params (or {"unrepairable":true})│
  │  │           re-execute ONCE                                                      │
  │  │                                                                                 │
  │  │   QuickBooks(1).search_invoices ─► {7 pending invoices: INV-101..INV-107, $48,210}│
  │  │   notionApi(2).API-post-search  ─► {id:"1a2b3c4e", title:"test marketplace"}     │
  │  │   Gmail(4).send_message        ─► error: empty body  (needs invoice data first) │
  │  └───────────────────────────────────┬────────────────────────────────────────────┘
  │                                       ▼                                            │
  │  ┌── CONTINUATION CHECKER (completion LLM) — schema'd tools round-robin across ALL  │
  │  │   resolvable MCPs; planned+executed tools forced in; sees executed results        │
  │  │   output: {"action_check":[{"action","status":"met"|"missing","evidence"}],     │
  │  │            "tool_calls":[missing calls]}                                          │
  │  │   done-guard: {"done":true} ∧ any action "missing" → override false, run them    │
  │  │                                                                                 │
  │  │   action A "list invoices"      → met  (search_invoices)                          │
  │  │   action B "find notion parent" → met  (API-post-search)                          │
  │  │   action B "create notion page" → MISSING  (needs parent id + invoice text)      │
  │  │   action C "email summary"      → MISSING  (needs invoice text)                  │
  │  └───────────────────────────────────┬────────────────────────────────────────────┘
  │                                       ▼ 2 more call(s)
  │  ┌── PASS 2 ── dependent calls CONSUME pass-1 results                               │
  │  │   notionApi(2).API-post-page params={parent:{page_id:"1a2b3c4e"}, children:[…invoice summary…]}│
  │  │      ─► Created page ab12cd                                                      │
  │  │   Gmail(4).send_message params={to:…@gmail.com, subject:"Pending Invoices Summary",│
  │  │                                    body:"7 pending invoices (INV-101..107)…"}    │
  │  │      ─► Message id=msg-9988                                                      │
  │  └───────────────────────────────────┬────────────────────────────────────────────┘
  │                                       ▼
  │      CONTINUATION CHECKER → all actions "met" → {"done": true} → BREAK              │
  └───────────────────────────────────┬─────────────────────────────────────────────┘
                                       │  each tool_call dispatched below
        ┌──────────────────────────────┴──────────────────────────────┐
        ▼ transport_type == ?                                            ▼
  ┌─────────────────────────────────┐               ┌────────────────────────────────────┐
  │ 9A. MCP RUNTIME (stdio/sse/HTTP) │               │ 10. PROVIDER EXECUTOR (platform_int)│
  │   official `mcp` SDK ClientSession│               │   httpx REST — provider-AGOSTIC      │
  │   [SEC #8–#9]                     │               │   render_http → {method,url,hdrs,json}│
  │   pool key (server_id, cred.id)   │               │   auth_scheme: oauth2|api_key|none   │
  │   ├─ load ProviderConnection      │               │   ├─ load ProviderConnection         │
  │   │   not connected ─► isError     │               │   │   not connected ─► isError       │
  │   ├─ ensure_valid_token           │               │   ├─ ensure_valid_token (oauth2)    │
  │   ├─ decrypt creds → stdio env /  │               │   ├─ decrypt token/key → Bearer/hdr  │
  │   │   materialized files; or auth  │               │   ├─ httpx.request                  │
  │   │   headers (sse/HTTP)           │               │   │   401 ─► TokenExpiredError       │
  │   ├─ auth-fingerprint (sha256)     │               │   │        ─► refresh_tokens + RETRY│
  │   │   changed (token refresh) ─►  │               │   │        (ReconnectRequired ─► err)│
  │   │   recreate pooled session      │               │   └─ optional http.transform         │
  │   └─ initialize() → tools/call    │               │      (e.g. Gmail MIME → text)       │
  └──────────────┬──────────────────┘               └───────────────────┬────────────────┘
                 ▼                                                         ▼
        ┌──────────────────────┐                               ┌──────────────────────────┐
        │  notionApi (npx stdio)│                               │ QuickBooks API · Gmail API│
        │  child process        │                               │ (external REST)          │
        └──────────┬───────────┘                               └─────────────┬────────────┘
                   ▼                                                          ▼
              Notion API                                              Intuit / Gmail servers
                   │                                                          │
                   └────────────────────────────┬─────────────────────────────┘
                                                  ▼
                                   RAW TOOL ENVELOPE  {content, structured_content, isError}
                                   (one per executed call — returned UNFORMATTED)
                                                  │
                                                  ▼
  ┌─────────────────────────────────────────────────────────────────────────────────┐
  │ 11. RESULT HANDLING — RAW, NOT SUMMARIZED  [SEC #11]                              │
  │     The LLM NEVER summarizes/renders tool output. The reply is a deterministic     │
  │     string the planner builds itself from executed/failed steps:                  │
  │       reply = "Executed 5 tools:\n"                                               │
  │              "1) QuickBooks.search_invoices ✓\n2) notionApi.API-post-search ✓\n"  │
  │              "3) Gmail.send_message ✓\n4) notionApi.API-post-page ✓\n5) Gmail.send_message ✓"│
  │     tool_calls = executed only (5)   tool_results = 5 raw envelopes (JSON strings) │
  │     (a failed step → "❌ <mcp>.<tool> — <reason>"; if nothing ran → first failure)  │
  └───────────────────────────────────┬─────────────────────────────────────────────┘
                                       ▼
  ┌─────────────────────────────────────────────────────────────────────────────────┐
  │ 12. PERSIST + POLL                                                                │
  │     DATA PLANE: add_message(client_db, cred.id, thread_id, "assistant",          │
  │                              reply, tool_calls, tool_results, suggested_connection)│
  │     (on exception ─► add_message("error", str(exc)))                              │
  │     in-memory ChatTask.status = done | error  (TTL 600s)                           │
  │     Frontend polls GET /api/v1/client/chat/{task_id}  (~500 ms; owner_id-checked)  │
  │       └─ another tenant's task_id ─► 404                                          │
  └───────────────────────────────────┬─────────────────────────────────────────────┘
                                       ▼
  ┌─────────────────────────────────────────────────────────────────────────────────┐
  │ 13. CLIENT FRONTEND (Svelte)                                                      │
  │     renders reply + the raw tool_results (the actual external-service responses)   │
  └───────────────────────────────────┬─────────────────────────────────────────────┘
                                       ▼
                                     USER

╔══════════════════════════════════════════════════════════════════════════════════════╗
║  ONE-LINE FLOW SUMMARY (logged at the end of every turn — grep task=9f3a7c):          ║
║  flow task=9f3a7c → llm=gemini/gemini-3.7-flash [route 0ms]                           ║
║    → mcp=QuickBooks(1).search_invoices [exec 1340ms]                                   ║
║    → mcp=notionApi(2).API-post-search [exec 820ms]                                     ║
║    → mcp=Gmail(4).send_message [exec 410ms]                                            ║
║    → mcp=notionApi(2).API-post-page [exec 990ms]                                       ║
║    → mcp=Gmail(4).send_message [exec 540ms] (5 tools)                                  ║
║    → done [total 6120ms] status=tool_executed note=stage_a=612ms                       ║
╚══════════════════════════════════════════════════════════════════════════════════════╝

╔══════════════════════════════════════════════════════════════════════════════════════╗
║  SECURITY CHECKPOINTS (in execution order):                                           ║
║  #1  X-Client-Key present ─► 401 if missing                                           ║
║  #2  ClientCredential active & valid ─► 401 if revoked                                 ║
║  #3  thread_id belongs to this tenant ─► 404 if foreign                               ║
║  #4  client_mcp_access row ─► unconnected ⇒ suggested_connection, never executed       ║
║  #5  Stage A routes only CONNECTED MCPs; resolvable set also only connected            ║
║  #6  Tool exists on resolved MCP (ambiguous names ─► no guess; surface real names)     ║
║  #7  Params coerced to input_schema (type mismatches JSON-encoded)                     ║
║  #8  ProviderConnection present & is_connected                                         ║
║  #9  OAuth token valid / refreshed once / else ReconnectRequired                       ║
║  #10 Execute via MCP runtime OR provider executor                                      ║
║  #11 RAW envelope returned to user only — LLM NEVER sees keys/tokens/credentials       ║
║                                                                                        ║
║  SECRET HANDLING: Fernet-encrypted at rest (ENCRYPTION_KEY); decrypted only inside the ║
║  backend at execution time → stdio env/files OR Authorization header; NEVER put in an ║
║  LLM prompt, NEVER logged (auth-fingerprint is sha256). Pool keyed (server_id,cred.id) ║
║  so one tenant's authenticated transport is never reused by another.                   ║
╚══════════════════════════════════════════════════════════════════════════════════════╝

  [§7b] LEGACY COMBINED ROUTE (safety net — runs if any Stage-B picker fails OR all
        pickers return empty, e.g. greetings): builds full _build_manifest + system_prompt
        with connected+unconnected+orchestration_metadata; single LLM call may emit
        tool_call (single) or tool_calls (array); empty ─► reply=reason, suggested_connection.
        If manifest empty AND no unconnected ─► "No active MCP integrations available".
```

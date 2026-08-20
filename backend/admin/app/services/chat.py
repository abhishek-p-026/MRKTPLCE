"""NLP chat service for the client gateway.

Turns a natural-language message into an MCP tool call and returns a friendly
summary. Flow per message:

1. Build a compact manifest of every active MCP server + its tools.
2. Ask an OpenAI-compatible LLM (``LLM_BASE_URL``/``LLM_MODEL``) to pick the
   tool and produce JSON arguments (or say no tool is needed).
3. If a tool was chosen, execute it through the exact same code path as the
   gateway's ``/mcps/{id}/call`` (platform-internal → provider executor,
   otherwise → MCP runtime).
4. Send the raw tool result back to the LLM so it can summarize it in plain
   language for the chat UI.

The LLM sees only the public tool catalog (name + description + input_schema),
never credentials or raw tokens.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.client_credential import ClientCredential
from app.models.mcp import MCPServer, MCPTransportType
from app.models.provider_connection import ProviderConnection
from app.services import mcp_runtime, provider_config, provider_auth, provider_executor

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are the MRKTPLC Client Gateway assistant. Your job is to FULFILL
the user's natural-language request by calling tools against the available MCP integrations,
then explain what you did in simple language.

You will often need MULTIPLE tools in sequence. For example, a tool's description may say
"call read_me first for the format" — in that case call read_me first, then USE its output
to build the next call (e.g. create_view) and call it. Do NOT stop after a documentation /
reference tool just because you now have information — keep going until the user's ACTUAL
GOAL is accomplished (e.g. the diagram is drawn, the record is created, the data is returned).

CRITICAL — when to stop:
- Return {"tool_call": {...}} as long as another tool call is needed to fulfill the request.
- Return {"tool_call": null, "reason": "<final answer>"} ONLY when the request is FULLY
  completed (the action has been performed) OR when no available tool can accomplish it.
  Returning tool_call: null ENDS the turn — so never use it to say "I'm ready to do X next";
  instead actually issue the tool_call for X.

Available integrations and tools are listed below. The "params" must match each tool's
input_schema (use string IDs where the schema expects strings). Prior tool calls and their
results (if any) are also provided — use them to drive the NEXT step.

Respond with a single JSON object in exactly this shape (never an array):
{"tool_call": {"mcp_id": <number>, "tool_name": "<name>", "params": {...}}, "reason": "<short reason>"}

Rules:
- For the CURRENT step, pick the best-matching tool. If no tool applies at all, use
  tool_call: null and explain why.
- Keep params minimal but complete — only include keys the tool's input_schema accepts.
- If the user asks for a list, prefer search_/get_ tools with limit where supported.
- WhatsApp recipient numbers MUST be full international format, digits only, with a country code
  (e.g. 919210594831 for an Indian number). NEVER send to a bare 10-digit number without its
  country code — add "91" yourself when the user gives a 10-digit Indian mobile number.
- Use the EXACT tool names from the manifest — do NOT invent REST-style names. For the Notion
  (notionApi) integration the real names are short operation names: API-post-search (search pages),
  API-patch-block-children (append content to a page), API-get-block-children (read a page's
  content), API-post-page (create a page). Never emit API-patch-blocks-block_id-children or
  API-post-pages — use the exact names listed.
- Notion saves — DEFAULT to the latest page, never ask which:
  * If the user asks to SAVE/WRITE/ADD content to Notion but does NOT name a specific page, call
    API-post-search with sort {"direction":"descending","timestamp":"last_edited_time"}, then append
    the content to the FIRST (most recently edited) result's page id using API-patch-block-children.
    Do NOT ask the user which page — just save to the latest one and tell them the page title you used.
  * Only ask for a page name if the user's request is ambiguous about WHICH existing page AND no
    recent page is an obvious fit.
  * To append text, build a paragraph block under "children":
    {"object":"block","type":"paragraph","paragraph":{"rich_text":[{"type":"text","text":{"content":"..."}}]}}.
- Notion new pages — CREATE and return the URL:
  * If the user asks to CREATE a new page, use API-post-page (parent it under the page they name, or
    under the first search result if none is named). The create result returns the new page's id.
  * In your final reply, include the page's URL so the user can open it:
    https://www.notion.so/<page_id-with-dashes-removed> (strip the dashes from the id, or use the
    "url"/"public_url" field if the result provides one).
- Some tool names appear in MULTIPLE integrations and are shown prefixed (e.g.
  "Gmail.send_message" vs "WhatsApp (Personal).send_message"). Use the integration the
  user asked about (e.g. "whatsapp" → the WhatsApp one) and return the FULL prefixed name.
- Use prior tool results to inform the next step — do not repeat a tool that already
  succeeded unless the user asks for something new.
- Do NOT wrap the JSON object in a list or array.
"""

SUMMARY_PROMPT = """You are the MRKTPLC Client Gateway assistant. One or more tools were executed in
sequence to fulfill the user's request; their per-step results are below. Summarize the OUTCOME
for the user in 1-4 short sentences of plain language (reply in the same language the user wrote in).
Focus on what was actually accomplished in the LATEST action step (e.g. a diagram was drawn, a
record was created, data was returned) — not on intermediate documentation/reference steps. If the
final result is an error, say so clearly and suggest the fix. Do NOT invent data that is not in the
results, and do NOT say you are "ready to" do something that a step already did.

Per-step tool results:
{result}
"""


class ChatError(Exception):
    """Raised when the chat pipeline cannot complete (LLM down, no tools, etc.)."""


def _chat_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if settings.LLM_API_KEY:
        headers["Authorization"] = f"Bearer {settings.LLM_API_KEY}"
    return headers


async def _llm_chat(
    messages: list[dict[str, str]],
    *,
    temperature: float = 0.0,
    max_tokens: int = 1500,
    json_mode: bool = False,
) -> str:
    """Call the OpenAI-compatible endpoint and return the assistant content."""
    if not settings.LLM_BASE_URL:
        raise ChatError("LLM_BASE_URL is not configured")
    if not settings.LLM_API_KEY:
        raise ChatError(
            f"No API key configured for LLM_PROVIDER={settings.LLM_PROVIDER!r}. "
            f"Set LLM_API_KEY (or the provider-specific key, e.g. GEMINI_API_KEY) "
            f"in .env / docker-compose to enable NLP Chat."
        )
    url = settings.LLM_BASE_URL.rstrip("/") + "/chat/completions"
    payload = {
        "model": settings.LLM_MODEL,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    try:
        async with httpx.AsyncClient(timeout=settings.LLM_TIMEOUT) as client:
            resp = await client.post(url, headers=_chat_headers(), json=payload)
    except httpx.HTTPError as e:
        raise ChatError(f"LLM request failed: {e}") from e

    if resp.status_code >= 400:
        detail = resp.text[:500]
        raise ChatError(f"LLM returned {resp.status_code}: {detail}")

    try:
        data = resp.json()
        msg = data["choices"][0]["message"]
    except (ValueError, KeyError, IndexError) as e:
        raise ChatError(f"Unexpected LLM response: {e}") from e
    # Some OpenAI-compatible providers (notably Gemini) occasionally return a
    # message with content=null / no content key (e.g. a thinking-only turn or
    # a truncated response). Tolerate that instead of crashing the chat turn:
    # fall back to reasoning fields, then to an empty string so the caller's
    # "no content -> {}" path handles it gracefully.
    content = msg.get("content")
    if not content:
        content = msg.get("reasoning_content") or msg.get("reasoning") or ""
    return content or ""


def _extract_json(text: str) -> str:
    """Pull the largest balanced {...} object out of arbitrary LLM output."""
    if not text:
        return ""
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return text
    return text[start : end + 1]


async def _llm_json(messages: list[dict[str, str]]) -> Any:
    """Ask the LLM for JSON; returns the parsed dict/list or {} on failure."""
    content = await _llm_chat(messages, json_mode=True)
    if not content:
        return {}
    text = content.strip()
    # Strip code fences if the model wrapped JSON in ```json ... ```.
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    try:
        return json.loads(text)
    except (ValueError, TypeError) as e:
        logger.warning("LLM returned non-JSON: %s", content[:200])
        raise ChatError(f"LLM did not return valid JSON: {e}") from e


async def _load_active_mcps(
    db: AsyncSession, client_db: AsyncSession, cred: ClientCredential
) -> list[MCPServer]:
    # MCPServer is control-plane → db (agent_admin.db); ClientMCPAccess is
    # data-plane → client_db (agent_client.db).
    result = await db.execute(select(MCPServer).where(MCPServer.status == "active"))
    mcps = list(result.scalars().all())
    from app.services import client_mcp_access
    return [
        m for m in mcps
        if await client_mcp_access.get_mcp_access(client_db, cred.id, m.id)
    ]


def _tool_catalog_for(mcp: MCPServer) -> list[dict]:
    """Public tool catalog [{name, description, input_schema}] for one server."""
    if MCPTransportType(mcp.transport_type) == MCPTransportType.PLATFORM_INTERNAL:
        try:
            config = provider_config.load_provider_config(mcp)
            return provider_config.get_tool_catalog(config)
        except provider_config.ProviderConfigError:
            return []
    caps = mcp.capabilities or {}
    return [t for t in (caps.get("tools") or []) if isinstance(t, dict)]


def _build_manifest(mcps: list[MCPServer]) -> list[dict]:
    """Compact tool manifest for the LLM prompt.

    Tool names that collide across integrations (Gmail and WhatsApp both expose
    ``send_message``) are prefixed with the MCP name so the LLM can disambiguate
    them (``Gmail.send_message`` vs ``WhatsApp (Personal).send_message``). The
    raw names stay unprefixed for lookups — ``_split_qualified`` splits the
    qualified form back into (mcp_name, tool_name).
    """
    catalog = [(mcp, _tool_catalog_for(mcp)) for mcp in mcps]
    counts: dict[str, int] = {}
    for _mcp, tools in catalog:
        for t in tools:
            name = t.get("name")
            if name:
                counts[name] = counts.get(name, 0) + 1

    manifest = []
    for mcp, tools in catalog:
        if not tools:
            continue
        entry_tools = []
        for t in tools:
            name = t.get("name")
            if name and counts.get(name, 0) > 1:
                name = f"{mcp.name}.{name}"
            entry_tools.append({
                "name": name,
                "description": (t.get("description") or "")[:400],
                "input_schema": t.get("input_schema") or {"type": "object", "properties": {}},
            })
        manifest.append({
            "mcp_id": mcp.id,
            "mcp_name": mcp.name,
            "transport_type": mcp.transport_type,
            "tools": entry_tools,
        })
    return manifest


async def _execute_tool(
    client_db: AsyncSession,
    mcp: MCPServer,
    cred: ClientCredential,
    tool_name: str,
    params: dict[str, Any],
) -> dict[str, Any]:
    """Execute one tool exactly like the gateway /mcps/{id}/call endpoint.

    ``client_db`` is the data-plane session (→ agent_client.db): only
    ``ProviderConnection`` (and token refresh via it) is touched here. ``mcp``
    is an already-loaded control-plane object, so no admin-DB access is needed.
    """
    if MCPTransportType(mcp.transport_type) == MCPTransportType.PLATFORM_INTERNAL:
        try:
            config = provider_config.load_provider_config(mcp)
        except provider_config.ProviderConfigError as e:
            return {"isError": True, "error": f"Invalid provider config: {e}"}
        conn_result = await client_db.execute(
            select(ProviderConnection).where(
                ProviderConnection.client_credential_id == cred.id,
                ProviderConnection.mcp_id == mcp.id,
            )
        )
        conn = conn_result.scalar_one_or_none()
        if not conn or not conn.is_connected:
            return {"isError": True, "error": "Provider not connected for this client"}
        if provider_config.requires_redirect(config):
            try:
                await provider_auth.ensure_valid_token(conn, client_db, config)
            except provider_auth.ReconnectRequiredError as e:
                return {"isError": True, "error": str(e)}
        try:
            return await provider_executor.execute_provider_tool(mcp, tool_name, params, conn)
        except provider_executor.TokenExpiredError:
            try:
                await provider_auth.refresh_tokens(conn, client_db, config)
            except provider_auth.ReconnectRequiredError as e:
                return {"isError": True, "error": str(e)}
            return await provider_executor.execute_provider_tool(mcp, tool_name, params, conn)

    conn = None
    if (mcp.config or {}).get("credentials_fields"):
        conn_result = await client_db.execute(
            select(ProviderConnection).where(
                ProviderConnection.client_credential_id == cred.id,
                ProviderConnection.mcp_id == mcp.id,
            )
        )
        conn = conn_result.scalar_one_or_none()
        if not conn or not conn.is_connected:
            return {"isError": True, "error": "Provider not connected for this client"}
        try:
            await provider_auth.ensure_valid_token_for_server(conn, client_db, mcp)
        except provider_auth.ReconnectRequiredError as e:
            return {"isError": True, "error": str(e)}

    try:
        return await mcp_runtime.call_tool(mcp, tool_name, params, conn=conn)
    except mcp_runtime.MCPRuntimeError as e:
        return {"isError": True, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"isError": True, "error": f"MCP call failed: {e}"}


def _tool_result_text(result: dict[str, Any]) -> str:
    """Flatten an execution envelope into a plain string for the LLM summary."""
    if result.get("isError"):
        return json.dumps({"error": result.get("error", "unknown error")}, ensure_ascii=False)
    content = result.get("content")
    if isinstance(content, list):
        parts = []
        for block in content:
            text = block.get("text") if isinstance(block, dict) else None
            if text:
                parts.append(text)
        if parts:
            return "\n".join(parts)
    return json.dumps(result, ensure_ascii=False, default=str)


def _ready_message(result_text: str) -> str | None:
    """If a single tool result is a simple action confirmation (JSON carrying a
    human-readable ``message`` string, e.g. WhatsApp send tools), return that
    message so we can reply without an extra summarizer LLM round-trip."""
    if not isinstance(result_text, str):
        return None
    try:
        data = json.loads(result_text)
    except (ValueError, TypeError):
        return None
    if isinstance(data, dict) and isinstance(data.get("message"), str) and data.get("message"):
        return data["message"]
    return None


EXCALIDRAW_EXPORT_TOOL = "export_to_excalidraw"


async def _excalidraw_export_link(
    client_db: AsyncSession,
    mcps: list[MCPServer],
    cred: ClientCredential,
    tool_calls: list[dict[str, Any]],
) -> str | None:
    """If an Excalidraw ``create_view`` was executed, return a shareable URL for
    the last drawn diagram by calling ``export_to_excalidraw`` on the same MCP.
    The official Excalidraw MCP renders diagrams as a rich chat widget that plain
    clients cannot display, so we surface the diagram via a shareable link."""
    for tc in reversed(tool_calls):
        if tc.get("tool_name") != "create_view":
            continue
        mcp = next((m for m in mcps if m.id == int(tc.get("mcp_id") or 0)), None)
        elements = (tc.get("params") or {}).get("elements")
        if not mcp or not elements:
            continue
        # export_to_excalidraw expects a full serialized Excalidraw scene
        # ({"type","version","elements",...}), NOT a bare elements array — a bare
        # array is uploaded as-is and excalidraw.com renders it as a blank canvas.
        try:
            elements_list = json.loads(elements) if isinstance(elements, str) else elements
        except (ValueError, TypeError):
            elements_list = elements
        if not isinstance(elements_list, list):
            elements_list = [elements_list]
        # Some models emit a pseudo "cameraUpdate" element alongside real ones;
        # it is not a valid Excalidraw element type, so drop anything unknown to
        # keep the exported scene clean (Excalidraw ignores unknown types anyway).
        known = [e for e in elements_list
                 if isinstance(e, dict) and e.get("type") in (
                     "rectangle", "ellipse", "diamond", "arrow", "line",
                     "freedraw", "text", "image", "frame", "embed",
                     "magicframe", "selection",
                 )]
        if known:
            elements_list = known
        scene = json.dumps({
            "type": "excalidraw",
            "version": 2,
            "elements": elements_list,
            "appState": {},
            "files": {},
        })
        try:
            res = await _execute_tool(client_db, mcp, cred, EXCALIDRAW_EXPORT_TOOL, {"json": scene})
            text = _tool_result_text(res)
        except Exception as e:  # noqa: BLE001
            logger.info("Excalidraw export_to_excalidraw failed: %s", e)
            continue
        match = re.search(r"https?://\S+", text)
        if match:
            return match.group(0).rstrip(".,)\"'")
    return None


async def _append_diagram_link(
    reply: str,
    client_db: AsyncSession,
    mcps: list[MCPServer],
    cred: ClientCredential,
    tool_calls: list[dict[str, Any]],
) -> str:
    """Append an Excalidraw shareable link to the reply when a diagram was drawn."""
    link = await _excalidraw_export_link(client_db, mcps, cred, tool_calls)
    if link:
        return f"{reply}\n\n🔗 Open diagram: {link}"
    return reply


_PARAM_KEYS = ("tool_params", "params", "args", "input", "parameters", "arguments")
_MCP_KEYS = ("mcp_name", "mcp", "integration", "server", "provider", "service")


def _split_qualified(name: str) -> tuple[str | None, str]:
    """Split an 'mcp:tool' or 'mcp.tool' string into (mcp_name, tool_name).
    A bare tool name returns (None, name)."""
    if not isinstance(name, str):
        return None, ""
    for sep in (":", "."):
        if sep in name:
            mcp_name, tool_name = name.split(sep, 1)
            return mcp_name.strip(), tool_name.strip()
    return None, name.strip()


def _coerce_params(value: Any) -> dict:
    """Accept params as a dict or a JSON string; return a dict."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return {}


def _spec_from(d: dict) -> tuple[Any, str | None, str, dict] | None:
    """Extract (mcp_id, mcp_name, tool_name, params) from one dict.

    Recurses into nested ``call``/``function`` containers and tolerates the many
    key names Gemini emits across calls (tool_name/name/tool, mcp_name/integration,
    params/args/input/tool_params, …). Returns None if no tool name is found.
    """
    # 1) Dive into nested dict containers (Gemini nests under "call"; OpenAI under "function").
    for nest in ("call", "function"):
        v = d.get(nest)
        if isinstance(v, dict):
            inner = _spec_from(v)
            if inner and inner[2]:
                return inner
    # 2) A string "call" field is a qualified "mcp:tool" / "mcp.tool" name.
    call_s = d.get("call")
    if isinstance(call_s, str):
        mcp_name, tool_name = _split_qualified(call_s)
        if tool_name:
            params = next((d.get(k) for k in _PARAM_KEYS if d.get(k) is not None), {})
            mcp_name = mcp_name or next(
                (d.get(k) for k in _MCP_KEYS if isinstance(d.get(k), str)), None
            )
            return d.get("mcp_id"), mcp_name, tool_name, _coerce_params(params) or {}
    # 3) A plain tool-name field (possibly qualified "mcp:tool"). "name" is
    #    ambiguous — some LLMs use it for the tool, others for the MCP/integration
    #    (e.g. {"name":"notionApi","tool":"API-patch-block-children"}). So prefer
    #    explicit tool keys (tool_name/tool/...) over "name"; when both an explicit
    #    tool key AND "name" are present, treat "name" as the MCP/integration.
    tn = next(
        (d.get(k) for k in ("tool_name", "tool", "action", "method", "op") if d.get(k) is not None),
        None,
    )
    mcp_name = None
    if not isinstance(tn, str):
        # No explicit tool key — fall back to "name" as the (qualified or bare) tool name.
        tn = d.get("name")
    elif isinstance(d.get("name"), str):
        # An explicit tool key was found, so "name" is the integration/MCP, not the tool.
        mcp_name = d.get("name")
    if not isinstance(tn, str):
        return None
    q_mcp, tool_name = _split_qualified(tn)
    mcp_name = q_mcp or mcp_name or next(
        (d.get(k) for k in _MCP_KEYS if isinstance(d.get(k), str)), None
    )
    params = next((d.get(k) for k in _PARAM_KEYS if d.get(k) is not None), {})
    return d.get("mcp_id"), mcp_name, tool_name, _coerce_params(params) or {}


def _normalize_tool_call(route: Any) -> dict | None:
    """Accept every LLM output shape seen in the wild and return
    {mcp_id, mcp_name, tool_name, params} or None.

    Gemini is inconsistent across calls (and ignores the requested JSON schema),
    so this is a generic, recursive extractor rather than a shape-by-shape parser.
    Observed shapes include:
    - {"tool_call": {"mcp_id":1, "tool_name":"x", "params":{}}}         (requested)
    - {"tool_calls": [{"function": {"name":"x","arguments":{...}}}]}   (OpenAI)
    - [{"tool_name":"x", "params":{}}]
    - [{"name":"Excalidraw:create_view", "params":{...}}]               (qualified name)
    - [{"call":"Excalidraw:read_me", "input":{}}]                       (string call)
    - [{"call":{"mcp_id":7,"tool_name":"read_me","tool_params":{}}}]    (dict call)
    - [{"call":{"integration":"Excalidraw","tool":"read_me","args":{}}}] (integration/tool)
    """
    items: list[dict] = []
    if isinstance(route, dict):
        raw = route.get("tool_call")
        if isinstance(raw, dict):
            items.append(raw)
        elif isinstance(raw, list):
            items.extend(raw)
        raw_calls = route.get("tool_calls")
        if isinstance(raw_calls, list):
            items.extend(raw_calls)
        if any(route.get(k) is not None for k in ("tool_name", "name", "call", "function")):
            items.append(route)
    elif isinstance(route, list):
        items.extend(route)

    for item in items:
        if not isinstance(item, dict):
            continue
        spec = _spec_from(item)
        if spec and spec[2]:
            mcp_id, mcp_name, tool_name, params = spec
            return {"mcp_id": mcp_id, "mcp_name": mcp_name, "tool_name": tool_name, "params": params}
    return None


def _coerce_params_to_schema(params: dict[str, Any], input_schema: dict | None) -> dict[str, Any]:
    """Coerce LLM-produced params to match a tool's input_schema.

    Some MCP tools declare a param as ``type: "string"`` that is really a
    JSON-serialized array/object (e.g. Excalidraw's ``create_view`` wants
    ``elements`` as a JSON-array *string*). LLMs naturally pass a real array/dict
    for such fields, which the server then rejects. When the schema declares a
    field as ``string`` but the model supplied a ``list``/``dict``, JSON-encode it.

    This is generic and schema-driven (no tool-specific branching) — it applies
    to any tool whose ``input_schema`` declares a string field.
    """
    if not isinstance(params, dict) or not isinstance(input_schema, dict):
        return params
    props = input_schema.get("properties") or {}
    out = dict(params)
    for key, value in params.items():
        if not isinstance(value, (list, dict)) or key not in props:
            continue
        decl = props.get(key) or {}
        declared = decl.get("type")
        types = declared if isinstance(declared, list) else [declared]
        if "string" in types and "array" not in types and "object" not in types:
            out[key] = json.dumps(value, ensure_ascii=False)
    return out


# --- Tool-name fuzzy resolution ---------------------------------------------
# Auto-generated MCP tool names are inconsistent and LLMs frequently emit a
# REST-style approximation that doesn't match the real name (e.g. the Notion
# MCP exposes "API-patch-block-children" but the model calls
# "API-patch-blocks-block_id-children"). Rather than fail, we correct the name
# to the real one — but ONLY when the normalized form matches exactly one real
# tool, so we never guess on genuinely ambiguous names (e.g. Notion's
# API-patch-page vs API-move-page both normalize to {patch, page}).

_VERB_MAP = {
    "retrieve": "get", "update": "patch", "create": "post",
    "list": "get", "query": "get", "move": "patch",
    "append": "patch", "new": "post", "add": "patch",
}
_NORM_NOISE = {"api", "a", "an", "the", "by", "for", "of", "to", "in", "on", "and", "with", "id"}


def _norm_tool_tokens(name: str) -> tuple[str, ...]:
    """Canonical token key for a tool name, used for safe fuzzy matching."""
    t = re.sub(r"^api[-_.]", "", (name or "").lower())
    out: list[str] = []
    for tok in re.split(r"[-_.]+", t):
        if not tok or tok in _NORM_NOISE or tok.isdigit():
            continue
        if tok.endswith("_id") or tok == "id":
            continue
        tok = _VERB_MAP.get(tok, tok)
        # singularize simple plurals (blocks -> block); leave -ss (e.g. "class").
        if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
            tok = tok[:-1]
        out.append(tok)
    return tuple(sorted(set(out)))


def _resolve_tool_name(mcp: MCPServer, tool_name: str) -> str | None:
    """Return the real tool name on ``mcp`` for an LLM-emitted ``tool_name``.

    Exact match wins. Otherwise the normalized form is matched against the
    catalog; a UNIQUE match is corrected (LLM name drift like
    API-patch-blocks-block_id-children -> API-patch-block-children). Ambiguous
    or no matches return None so the caller can surface the real names and let
    the router retry with an exact name.
    """
    names = [t.get("name") for t in _tool_catalog_for(mcp) if t.get("name")]
    if tool_name in names:
        return tool_name
    key = _norm_tool_tokens(tool_name)
    if not key:
        return None
    matches = [n for n in names if _norm_tool_tokens(n) == key]
    if len(matches) == 1:
        return matches[0]
    return None


def _extract_final_text(route: Any) -> str | None:
    """Pull a plain-language final answer out of a router response that carried no
    tool call. Gemini often returns a list with an ``answer``/``reason``/``text``
    field instead of the requested top-level ``reason``."""
    candidates: list[Any] = []
    if isinstance(route, dict):
        candidates.append(route)
    elif isinstance(route, list):
        candidates.extend(r for r in route if isinstance(r, dict))
    for c in candidates:
        for k in ("reason", "answer", "text", "summary", "response", "reply"):
            v = c.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
    return None


async def nlp_chat(
    db: AsyncSession,
    client_db: AsyncSession,
    cred: ClientCredential,
    message: str,
) -> dict[str, Any]:
    """Run one full chat turn: route → execute → (feed result back) → summarize.

    This is a bounded multi-step agent loop. Some integrations need more than one
    tool call to satisfy a request (e.g. Excalidraw's ``read_me`` docs must be
    fetched before ``create_view`` can build elements). The router is asked, after
    every tool result, whether another tool call is needed; it returns
    ``tool_call: null`` when it is ready to answer. Capped at ``MAX_STEPS``.

    ``db`` is the control-plane session (MCPServer reads); ``client_db`` is the
    data-plane session (ProviderConnection reads + token refresh). They are passed
    through to the helpers that touch each plane.
    """
    mcps = await _load_active_mcps(db, client_db, cred)
    manifest = _build_manifest(mcps)
    if not manifest:
        return {
            "reply": "No active MCP integrations are available to answer that. Ask your admin to activate a provider.",
            "tool_calls": [],
            "tool_results": [],
            "tool_call": None,
            "tool_result": None,
        }

    MAX_STEPS = 6
    manifest_blob = "Available integrations:\n" + json.dumps(manifest, ensure_ascii=False)
    prior_steps: list[dict[str, Any]] = []  # handed back to the router each step
    tool_calls: list[dict[str, Any]] = []
    tool_results: list[str] = []

    for step in range(1, MAX_STEPS + 1):
        route_msgs = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "system", "content": manifest_blob},
        ]
        if prior_steps:
            route_msgs.append(
                {
                    "role": "system",
                    "content": "Prior tool calls and their results so far (use these to drive the next step):\n"
                    + json.dumps(prior_steps, ensure_ascii=False)[:8000],
                }
            )
        route_msgs.append({"role": "user", "content": message})

        try:
            route = await _llm_json(route_msgs)
        except ChatError as e:  # noqa: PERF203
            logger.warning("nlp_chat step %d _llm_json failed: %s", step, e)
            # If we already executed some tools, fall through to summarize them;
            # otherwise surface the LLM error to the user.
            if tool_results:
                break
            return {
                "reply": str(e),
                "tool_calls": tool_calls,
                "tool_results": tool_results,
                "tool_call": tool_calls[-1] if tool_calls else None,
                "tool_result": "\n---\n".join(tool_results) or None,
            }

        tool_call = _normalize_tool_call(route)
        logger.info("nlp_chat step %d raw_route=%s normalized=%s", step, json.dumps(route, ensure_ascii=False)[:600], tool_call)

        # No (further) tool call → the router is done. If we have results to
        # summarize, break to the summary step; else return the router's reason.
        if not tool_call or not tool_call.get("tool_name"):
            if tool_results:
                break
            reason = _extract_final_text(route) or "No matching tool was found for that request."
            return {
                "reply": reason,
                "tool_calls": tool_calls,
                "tool_results": tool_results,
                "tool_call": None,
                "tool_result": None,
            }

        # Resolve the target MCP server (router may give mcp_id, mcp_name, or just
        # a bare tool name that we have to locate across integrations).
        mcp_id = tool_call.get("mcp_id")
        if not mcp_id:
            mcp_name = tool_call.get("mcp_name")
            if mcp_name:
                match = next((m for m in mcps if m.name.lower() == str(mcp_name).lower()), None)
                if match:
                    mcp_id = match.id
        tool_name = tool_call.get("tool_name")
        params = tool_call.get("params") or {}
        mcp = next((m for m in mcps if m.id == int(mcp_id or 0)), None)
        if not mcp:
            candidates = [
                m for m in mcps
                if any(t.get("name") == tool_name for t in _tool_catalog_for(m))
            ]
            if len(candidates) > 1:
                # Ambiguous bare tool name (e.g. send_message exists in Gmail and
                # WhatsApp) — prefer the integration the user actually named.
                msg_lower = message.lower()
                mcp = next(
                    (m for m in candidates if m.name.lower() in msg_lower),
                    None,
                ) or candidates[0]
            else:
                mcp = candidates[0] if candidates else None
        if not mcp:
            prior_steps.append(
                {"step": step, "tool_name": tool_name, "error": "Selected integration is not available"}
            )
            continue
        if not mcp_id:
            mcp_id = mcp.id

        # Resolve the real tool name on this MCP. LLMs sometimes emit a REST-style
        # approximation (e.g. "API-patch-blocks-block_id-children") that doesn't
        # match the MCP's real tool name ("API-patch-block-children"); correct it
        # when the normalized form maps to exactly one real tool. If no match,
        # surface the available tool names so the router can retry with an exact
        # name instead of failing with "Method not found".
        resolved = _resolve_tool_name(mcp, tool_name)
        if not resolved:
            avail = [t.get("name") for t in _tool_catalog_for(mcp) if t.get("name")]
            prior_steps.append({
                "step": step,
                "tool_name": tool_name,
                "error": f"Tool {tool_name!r} is not available on {mcp.name}. "
                         f"Available tools: {avail}",
            })
            continue
        if resolved != tool_name:
            logger.info("nlp_chat tool name corrected: %r -> %r", tool_name, resolved)
            tool_name = resolved

        # Schema-driven coercion: e.g. JSON-encode list/dict params the tool
        # declares as string (Excalidraw's `elements` wants a JSON-array string).
        tool_def = next(
            (t for t in _tool_catalog_for(mcp) if t.get("name") == tool_name), None
        )
        params = _coerce_params_to_schema(params, tool_def.get("input_schema") if tool_def else None)

        result = await _execute_tool(client_db, mcp, cred, tool_name, params)
        result_text = _tool_result_text(result)
        logger.info(
            "nlp_chat step %d executed %s.%s input=%s result=%s",
            step, mcp.name, tool_name,
            json.dumps(params, ensure_ascii=False, default=str)[:400],
            result_text[:400],
        )
        tool_calls.append(
            {"mcp_id": mcp_id, "mcp_name": mcp.name, "tool_name": tool_name, "params": params}
        )
        tool_results.append(result_text)
        prior_steps.append(
            {
                "step": step,
                "mcp_name": mcp.name,
                "tool_name": tool_name,
                "params": params,
                "result": result_text[:4000],
            }
        )

    if not tool_results:
        return {
            "reply": "I wasn't able to complete that request.",
            "tool_calls": tool_calls,
            "tool_results": tool_results,
            "tool_call": None,
            "tool_result": None,
        }

    combined = "\n---\n".join(tool_results)
    # Single-step action confirmations (e.g. WhatsApp send tools returning
    # {"success": true, "message": "..."}) already carry the user-facing reply —
    # skip the summarizer LLM round-trip for a fast response.
    if len(tool_results) == 1:
        ready = _ready_message(tool_results[0])
        if ready:
            logger.info("nlp_chat using tool message directly (no summary LLM)")
            return {
                "reply": await _append_diagram_link(ready, client_db, mcps, cred, tool_calls),
                "tool_calls": tool_calls,
                "tool_results": tool_results,
                "tool_call": tool_calls[-1],
                "tool_result": combined,
            }
    # Build a per-step digest for the summarizer. A single step (e.g. read_me)
    # can return a huge doc that would otherwise crowd out later action results
    # when the combined text is truncated — so cap each step's result and label
    # it, ensuring the final action's outcome is always visible to the summarizer.
    digest = "\n".join(
        f"[Step {i + 1}] {tc.get('mcp_name')} → {tc.get('tool_name')}:\n"
        f"{(tr[:2500]).strip()}"
        for i, (tc, tr) in enumerate(zip(tool_calls, tool_results))
    )
    summary_msgs = [
        {"role": "system", "content": SUMMARY_PROMPT.format(result=digest[:12000])},
        {"role": "user", "content": message},
    ]
    try:
        reply = (await _llm_chat(summary_msgs, temperature=0.3)).strip()
    except ChatError:
        reply = ""
    # If the summarizer returned nothing useful (empty content / error), fall
    # back to the raw tool results so the user is never left with a blank reply.
    if not reply:
        reply = combined

    return {
        "reply": await _append_diagram_link(reply, client_db, mcps, cred, tool_calls),
        "tool_calls": tool_calls,
        "tool_results": tool_results,
        # Backward-compatible singular fields (last call / combined result):
        "tool_call": tool_calls[-1],
        "tool_result": combined,
    }
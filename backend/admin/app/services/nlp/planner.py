"""The single-pass planner: route → execute → return the raw tool result.

``nlp_chat`` is the entry point used by the client gateway's ``/chat`` task.
Unlike the previous multi-step agent loop, this planner makes exactly ONE route
call, executes the chosen tool, and returns the unformatted tool response. No
tool output is ever sent back to the LLM for summarization, extraction, or
rendering, and no query classifier is used — every query is treated as a tool
request.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.client_credential import ClientCredential
from app.services.nlp.llm_client import ChatError, _llm_json
from app.services.nlp.manifest import (
    _build_manifest,
    _load_active_mcps_partitioned,
    _resolve_tool_name,
    _tool_catalog_for,
)
from app.services.nlp.prompts import render_system_prompt
from app.services.nlp.routing import _coerce_params_to_schema, _normalize_tool_call
from app.services.nlp.tool_executor import _execute_tool

logger = logging.getLogger(__name__)


async def nlp_chat(
    db: AsyncSession,
    client_db: AsyncSession,
    cred: ClientCredential,
    message: str,
) -> dict[str, Any]:
    """Run one full chat turn: route → execute → return the raw tool result.

    The planner picks the best-matching MCP + tool for the user's request in a
    single router LLM call, executes it, and hands the raw tool envelope
    straight back. No LLM summarization / extraction / rendering is performed.

    ``db`` is the control-plane session (MCPServer reads); ``client_db`` is the
    data-plane session (ProviderConnection reads + token refresh). They are
    passed through to the helpers that touch each plane.
    """
    partitioned_mcps = await _load_active_mcps_partitioned(db, client_db, cred, query=message)
    mcps = partitioned_mcps["connected"]
    
    manifest = _build_manifest(mcps)
    if not manifest and not partitioned_mcps["unconnected"]:
        return {
            "reply": "No active MCP integrations are available to answer that. Ask your admin to activate a provider.",
            "tool_calls": [],
            "tool_results": [],
            "tool_call": None,
            "tool_result": None,
        }

    manifest_blob = json.dumps(manifest, ensure_ascii=False)
    unconnected_str = "\n".join([f"- {m.name} (Provider: {m.provider}): {m.description or 'No description'}" for m in partitioned_mcps["unconnected"]])
    
    system_prompt = render_system_prompt(manifest_blob, unconnected_str)
    
    route_msgs = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": message},
    ]

    try:
        route = await _llm_json(route_msgs)
    except ChatError as e:  # noqa: PERF203
        logger.warning("nlp_chat route failed: %s", e)
        return {
            "reply": str(e),
            "tool_calls": [],
            "tool_results": [],
            "tool_call": None,
            "tool_result": None,
        }

    logger.info("nlp_chat raw_route=%s", json.dumps(route, ensure_ascii=False)[:600])

    tool_call = _normalize_tool_call(route)
    if not tool_call or not tool_call.get("tool_name"):
        return {
            "reply": route.get("reason") or route.get("message") or route.get("description") or "No matching tool was found for that request.",
            "tool_calls": [],
            "tool_results": [],
            "tool_call": None,
            "tool_result": None,
            "suggested_connection": route.get("suggested_connection"),
        }

    # Resolve the target MCP server (router may give mcp_id, mcp_name, or only a
    # bare tool name we have to locate across integrations).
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
        if candidates:
            msg_lower = message.lower()
            mcp = next(
                (m for m in candidates if m.name.lower() in msg_lower),
                None,
            ) or candidates[0]
    if not mcp:
        fallback_msg = route.get("reason") or route.get("message") or route.get("description") or "No matching tool was found for that request."
        return {
            "reply": fallback_msg,
            "tool_calls": [],
            "tool_results": [],
            "tool_call": None,
            "tool_result": None,
            "suggested_connection": route.get("suggested_connection"),
        }
    if not mcp_id:
        mcp_id = mcp.id

    # Resolve the real tool name on this MCP. LLMs sometimes emit a REST-style
    # approximation (e.g. "API-patch-blocks-block_id-children") that doesn't
    # match the MCP's real tool name; correct it when the normalized form maps
    # to exactly one real tool. If no match, surface the available tool names.
    resolved = _resolve_tool_name(mcp, tool_name)
    if not resolved:
        avail = [t.get("name") for t in _tool_catalog_for(mcp) if t.get("name")]
        return {
            "reply": (
                f"Tool {tool_name!r} is not available on {mcp.name}. "
                f"Available tools: {avail}"
            ),
            "tool_calls": [],
            "tool_results": [],
            "tool_call": None,
            "tool_result": None,
        }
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
    raw = json.dumps(result, ensure_ascii=False, default=str)
    logger.info(
        "nlp_chat executed %s.%s input=%s result=%s",
        mcp.name, tool_name,
        json.dumps(params, ensure_ascii=False, default=str)[:400],
        raw[:400],
    )

    call = {"mcp_id": mcp_id, "mcp_name": mcp.name, "tool_name": tool_name, "params": params}
    return {
        "reply": f"Tool executed: {mcp.name} → {tool_name}.",
        "tool_calls": [call],
        "tool_results": [raw],
        "tool_call": call,
        "tool_result": raw,
    }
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
import time
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.client_credential import ClientCredential
from app.services.nlp.llm_client import ChatError, _llm_json, _llm_ident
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

_ARROW = "→"


def _emit_flow(
    trace_id: str,
    llm_ident: str,
    *,
    status: str,
    route_ms: float | None = None,
    execute_ms: float | None = None,
    total_ms: float | None = None,
    mcp: str | None = None,
    mcp_id: int | None = None,
    tool: str | None = None,
    note: str | None = None,
) -> None:
    """Log one arrowed, at-a-glance summary per query (emitted at flow end).

    Keeps greppable ``key=value`` pieces inside one line so ``grep flow task=...``
    and ``grep flow`` still work, while the ``→`` chain makes the whole journey
    readable in the terminal without extra parsing.
    """
    parts = [f"flow task={trace_id}", f"→ llm={llm_ident}"]
    if route_ms is not None:
        parts.append(f"[route {route_ms}ms]")
    if mcp and tool:
        parts.append(f"→ mcp={mcp}({mcp_id}).{tool}")
    elif mcp:
        parts.append(f"→ mcp={mcp}({mcp_id})")
    if execute_ms is not None and mcp and tool:
        parts.append(f"[exec {execute_ms}ms]")
    if total_ms is not None:
        parts.append(f"→ done [total {total_ms}ms]")
    else:
        parts.append("→ done")
        parts.append(f"status={status}")
    if note:
        parts.append(f"note={note[:240]}")
    logger.info(" ".join(parts))


async def nlp_chat(
    db: AsyncSession,
    client_db: AsyncSession,
    cred: ClientCredential,
    message: str,
    trace_id: str = "",
) -> dict[str, Any]:
    """Run one full chat turn: route → execute → return the raw tool result.

    The planner picks the best-matching MCP + tool for the user's request in a
    single router LLM call, executes it, and hands the raw tool envelope
    straight back. No LLM summarization / extraction / rendering is performed.

    ``db`` is the control-plane session (MCPServer reads); ``client_db`` is the
    data-plane session (ProviderConnection reads + token refresh). They are
    passed through to the helpers that touch each plane.

    ``trace_id`` (default the caller's chat task id) correlates every log line
    from this turn so a single ``grep <trace_id>`` shows the whole query flow:
    input → planner inputs → LLM route (model name + ms) → MCP resolve/execute
    (mcp + tool + ms) → final structured ``flow`` summary.**
    """
    started = time.monotonic()
    trace_id = trace_id or "-"
    llm_ident = _llm_ident()
    logger.info(
        "nlp_chat start task=%s client=%s message=%r",
        trace_id, getattr(cred, "client_name", cred.id), message[:200],
    )
    partitioned_mcps = await _load_active_mcps_partitioned(db, client_db, cred, query=message)
    mcps = partitioned_mcps["connected"]

    manifest = _build_manifest(mcps)
    if not manifest and not partitioned_mcps["unconnected"]:
        total_ms = round((time.monotonic() - started) * 1000, 1)
        _emit_flow(
            trace_id, llm_ident,
            status="no_available_mcps",
            total_ms=total_ms,
        )
        return {
            "reply": "No active MCP integrations are available to answer that. Ask your admin to activate a provider.",
            "tool_calls": [],
            "tool_results": [],
            "tool_call": None,
            "tool_result": None,
            "suggested_connection": None,
        }

    manifest_blob = json.dumps(manifest, ensure_ascii=False)
    unconnected_list = []
    for m in partitioned_mcps["unconnected"]:
        s = f"- {m.name} (Provider: {m.provider}): {m.description or 'No description'}"
        if m.orchestration_metadata:
            s += f"\n  Orchestration: {json.dumps(m.orchestration_metadata, ensure_ascii=False)}"
        unconnected_list.append(s)
    unconnected_str = "\n".join(unconnected_list)

    logger.info(
        "nlp_chat inputs task=%s llm=%s connected=%d unconnected=%d manifest_tools=%d manifest_bytes=%d",
        trace_id, llm_ident, len(mcps), len(partitioned_mcps["unconnected"]),
        sum(len(m.get("tools") or []) for m in manifest) if manifest else 0,
        len(manifest_blob),
    )

    system_prompt = render_system_prompt(manifest_blob, unconnected_str)

    route_msgs = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": message},
    ]

    route_started = time.monotonic()
    try:
        route = await _llm_json(route_msgs)
    except ChatError as e:  # noqa: PERF203
        route_ms = round((time.monotonic() - route_started) * 1000, 1)
        total_ms = round((time.monotonic() - started) * 1000, 1)
        logger.warning(
            "nlp_chat route_failed task=%s llm=%s route_ms=%s error=%s",
            trace_id, llm_ident, route_ms, e,
        )
        _emit_flow(
            trace_id, llm_ident,
            status="route_failed",
            route_ms=route_ms, total_ms=total_ms,
            note=str(e),
        )
        return {
            "reply": str(e),
            "tool_calls": [],
            "tool_results": [],
            "tool_call": None,
            "tool_result": None,
            "suggested_connection": None,
        }
    route_ms = round((time.monotonic() - route_started) * 1000, 1)
    logger.info(
        "nlp_chat llm_route task=%s llm=%s route_ms=%s raw_route=%s",
        trace_id, llm_ident, route_ms, json.dumps(route, ensure_ascii=False)[:600],
    )

    tool_call = _normalize_tool_call(route)
    if not tool_call or not tool_call.get("tool_name"):
        logger.info(
            "nlp_chat no_tool task=%s llm=%s suggested_connection=%s reason=%s",
            trace_id, llm_ident, route.get("suggested_connection"),
            (route.get("reason") or route.get("message") or "")[:200],
        )
        total_ms = round((time.monotonic() - started) * 1000, 1)
        _emit_flow(
            trace_id, llm_ident,
            status="no_tool",
            route_ms=route_ms, total_ms=total_ms,
            note=(
                f"suggested_connection={route.get('suggested_connection')} "
                f"reason={route.get('reason') or route.get('message') or ''}"
            ),
        )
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
        logger.info(
            "nlp_chat no_mcp task=%s llm=%s tool=%s reason=%s",
            trace_id, llm_ident, tool_name, fallback_msg[:200],
        )
        total_ms = round((time.monotonic() - started) * 1000, 1)
        _emit_flow(
            trace_id, llm_ident,
            status="no_mcp",
            route_ms=route_ms, total_ms=total_ms,
            tool=tool_name,
            note=fallback_msg,
        )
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
        logger.info(
            "nlp_chat tool_unavailable task=%s llm=%s mcp=%s(%s) wanted=%s avail=%s",
            trace_id, llm_ident, mcp.name, mcp.id, tool_name, avail[:10],
        )
        total_ms = round((time.monotonic() - started) * 1000, 1)
        _emit_flow(
            trace_id, llm_ident,
            status="tool_unavailable",
            route_ms=route_ms, total_ms=total_ms,
            mcp=mcp.name, mcp_id=mcp.id, tool=tool_name,
            note=f"avail={avail}",
        )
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
        logger.info(
            "nlp_chat tool_corrected task=%s mcp=%s(%s) %r -> %r",
            trace_id, mcp.name, mcp.id, tool_name, resolved,
        )
        tool_name = resolved

    # Schema-driven coercion: e.g. JSON-encode list/dict params the tool
    # declares as string (Excalidraw's `elements` wants a JSON-array string).
    tool_def = next(
        (t for t in _tool_catalog_for(mcp) if t.get("name") == tool_name), None
    )
    params = _coerce_params_to_schema(params, tool_def.get("input_schema") if tool_def else None)
    logger.info(
        "nlp_chat resolve task=%s llm=%s mcp=%s(%s) tool=%s params=%s",
        trace_id, llm_ident, mcp.name, mcp.id, tool_name,
        json.dumps(params, ensure_ascii=False, default=str)[:300],
    )

    execute_started = time.monotonic()
    result = await _execute_tool(client_db, mcp, cred, tool_name, params)
    execute_ms = round((time.monotonic() - execute_started) * 1000, 1)
    raw = json.dumps(result, ensure_ascii=False, default=str)
    logger.info(
        "nlp_chat executed task=%s llm=%s mcp=%s(%s) tool=%s params=%s duration_ms=%s result=%s",
        trace_id, llm_ident, mcp.name, mcp.id, tool_name,
        json.dumps(params, ensure_ascii=False, default=str)[:400],
        execute_ms,
        raw[:400],
    )

    call = {"mcp_id": mcp_id, "mcp_name": mcp.name, "tool_name": tool_name, "params": params}
    total_ms = round((time.monotonic() - started) * 1000, 1)
    _emit_flow(
        trace_id, llm_ident,
        status="tool_executed",
        route_ms=route_ms,
        execute_ms=execute_ms,
        total_ms=total_ms,
        mcp=mcp.name, mcp_id=mcp.id, tool=tool_name,
    )
    return {
        "reply": f"Tool executed: {mcp.name} → {tool_name}.",
        "tool_calls": [call],
        "tool_results": [raw],
        "tool_call": call,
        "tool_result": raw,
    }
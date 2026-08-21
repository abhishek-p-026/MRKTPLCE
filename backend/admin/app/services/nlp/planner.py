"""The multi-step agent planner loop: route → execute → (feed result back) → summarize.

``nlp_chat`` is the entry point used by the client gateway's ``/chat`` task.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.client_credential import ClientCredential
from app.models.mcp import MCPServer
from app.services.nlp.diagram import _append_diagram_link
from app.services.nlp.llm_client import ChatError, _llm_chat, _llm_json
from app.services.nlp.manifest import (
    _build_manifest,
    _load_active_mcps,
    _resolve_tool_name,
    _tool_catalog_for,
)
from app.services.nlp.prompts import (
    CLASSIFIER_PROMPT,
    STRUCTURED_EXTRACT_PROMPT,
    SUMMARY_PROMPT,
    SYSTEM_PROMPT,
    UI_RENDER_PROMPT,
)
from app.services.nlp.routing import (
    _coerce_params_to_schema,
    _extract_final_text,
    _normalize_tool_call,
)
from app.services.nlp.tool_executor import _execute_tool, _ready_message, _tool_result_text

logger = logging.getLogger(__name__)

MAX_STEPS = 6


async def _classify_query(message: str) -> str:
    """Classify user query into "tool" or "general"."""
    msgs = [
        {"role": "system", "content": CLASSIFIER_PROMPT},
        {"role": "user", "content": message},
    ]
    try:
        res = await _llm_chat(msgs, max_tokens=200)
        cleaned = res.strip().lower()
        logger.info("Raw classifier model output: %r", cleaned)
        return cleaned
    except Exception as e:
        logger.exception("_classify_query failed with exception:")
        return "tool"  # Default fallback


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
    intent = await _classify_query(message)
    logger.info("nlp_chat classification intent=%r for message=%r", intent, message)
    if "general" in intent:
        logger.info("nlp_chat classified query as general: %r", message)
        reply_msgs = [
            {
                "role": "system",
                "content": "You are a helpful conversational assistant. Provide a direct, friendly, and beautifully formatted answer matching the user's tone (formal or informal). Do not mention tools or MCP integrations unless directly asked.",
            },
            {"role": "user", "content": message},
        ]
        try:
            reply = (await _llm_chat(reply_msgs)).strip()
        except ChatError as e:
            reply = str(e)
        return {
            "reply": reply,
            "tool_calls": [],
            "tool_results": [],
            "tool_call": None,
            "tool_result": None,
        }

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
            if step == 1:
                # If we couldn't find a matching MCP on step 1, the LLM probably just replied
                # with structured text we mis-parsed as a tool call. Fall back to returning the text!
                reason = _extract_final_text(route) or "No matching tool was found for that request."
                return {
                    "reply": reason,
                    "tool_calls": tool_calls,
                    "tool_results": tool_results,
                    "tool_call": None,
                    "tool_result": None,
                }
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
    # Phase 1: Try to extract a structured JSON response from the tool results
    extract_msgs = [
        {"role": "system", "content": STRUCTURED_EXTRACT_PROMPT.format(result=digest[:12000])},
        {"role": "user", "content": message},
    ]
    structured_json = None
    try:
        structured_json = await _llm_json(extract_msgs)
    except Exception as e:
        logger.warning("nlp_chat structured extraction failed: %s", e)

    reply = ""
    # Phase 2: If we successfully extracted structured JSON, render it to beautiful Markdown
    if structured_json and isinstance(structured_json, dict) and structured_json:
        logger.info("nlp_chat extracted structured JSON: %s", json.dumps(structured_json, ensure_ascii=False))
        render_msgs = [
            {"role": "system", "content": UI_RENDER_PROMPT.format(json_data=json.dumps(structured_json, ensure_ascii=False))},
            {"role": "user", "content": "Generate the beautiful user-facing Markdown."},
        ]
        try:
            reply = (await _llm_chat(render_msgs, temperature=0.2)).strip()
        except Exception as e:
            logger.warning("nlp_chat beautiful Markdown rendering failed: %s", e)

    # Fall back to the traditional SUMMARY_PROMPT if the structured pipeline failed or was bypassed
    if not reply:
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
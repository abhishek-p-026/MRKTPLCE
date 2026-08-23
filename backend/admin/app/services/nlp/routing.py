"""Parsing / normalization of raw LLM router output.

Every LLM output shape seen in the wild is reduced to the single canonical
``{mcp_id, mcp_name, tool_name, params}`` form (or None when no tool applies).
Pure functions — no I/O — so they are cheap to unit-test in isolation.
"""
from __future__ import annotations

import json
from typing import Any

from app.services.nlp.constants import _MCP_KEYS, _PARAM_KEYS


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


def _normalize_tool_calls(route: Any) -> list[dict]:
    """Return ALL normalized tool calls from ``route``, in order.

    Accepts every LLM output shape seen in the wild and returns a list of
    ``{mcp_id, mcp_name, tool_name, params}`` dicts. Unlike
    ``_normalize_tool_call`` (which returns only the first match), this is used
    for multi-intent queries where the router emits one tool call per action
    (``tool_calls`` array or a top-level list).

    Gemini is inconsistent across calls (and ignores the requested JSON schema),
    so this is a generic, recursive extractor rather than a shape-by-shape parser.
    Observed shapes include:
    - {\"tool_call\": {\"mcp_id\":1, \"tool_name\":\"x\", \"params\":{}}}
    - {\"tool_calls\": [{\"function\": {\"name\":\"x\",\"arguments\":{...}}}]}
    - [{\"tool_name\":\"x\", \"params\":{}}, {\"tool_name\":\"y\", \"params\":{}}]
    - [{\"name\":\"Excalidraw:create_view\", \"params\":{...}}]
    - [{\"call\":\"Excalidraw:read_me\", \"input\":{}}]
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

    out: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        spec = _spec_from(item)
        if spec and spec[2]:
            mcp_id, mcp_name, tool_name, params = spec
            out.append({"mcp_id": mcp_id, "mcp_name": mcp_name, "tool_name": tool_name, "params": params})
    return out


def _normalize_tool_call(route: Any) -> dict | None:
    """Return the FIRST normalized tool call from ``route`` (or None).

    Thin single-item wrapper over ``_normalize_tool_calls`` for callers that
    only ever handle one tool. A {\"tool_call\": null} reply (router explicitly
    said no tool) returns None.
    """
    if isinstance(route, dict) and route.get("tool_call") is None and "tool_call" in route:
        # The LLM correctly followed the prompt instructions to return {"tool_call": null, "reason": "..."}
        return None
    calls = _normalize_tool_calls(route)
    return calls[0] if calls else None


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
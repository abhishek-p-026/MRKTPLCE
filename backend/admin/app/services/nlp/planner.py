"""The single-pass planner: route → execute → return the raw tool result.

``nlp_chat`` is the entry point used by the client gateway's ``/chat`` task.
Unlike the previous multi-step agent loop, this planner makes exactly ONE route
call, executes the chosen tool, and returns the unformatted tool response. No
tool output is ever sent back to the LLM for summarization, extraction, or
rendering, and no query classifier is used — every query is treated as a tool
request.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.client_credential import ClientCredential
from app.services.nlp.llm_client import ChatError, _llm_json, _llm_ident
from app.services.nlp.manifest import (
    _build_manifest,
    _build_mcp_index,
    _identity_in_text,
    _load_active_mcps_partitioned,
    _resolve_tool_name,
    _tool_catalog_for,
)
from app.services.nlp.prompts import (
    render_mcp_select_prompt,
    render_system_prompt,
    render_tool_select_prompt,
)
from app.services.nlp.routing import _coerce_params_to_schema, _normalize_tool_calls
from app.services.nlp.tool_executor import _execute_tool

logger = logging.getLogger(__name__)

_ARROW = "→"
_MCP_SELECT_MIN_MCPS = 3  # skip stage A when only 1-2 integrations are connected
_TOOL_SCHEMA_BUDGET = 9000  # per-integration JSON budget for schema'd tool entries


def _emit_flow(
    trace_id: str,
    llm_ident: str,
    *,
    status: str,
    route_ms: float | None = None,
    total_ms: float | None = None,
    steps: list[dict] | None = None,
    note: str | None = None,
) -> None:
    """Log one arrowed, at-a-glance summary per query (emitted at flow end).

    ``steps`` is a list of executed-step dicts (``mcp``, ``mcp_id``, ``tool``,
    ``execute_ms``) rendered as a ``→ mcp(id).tool [exec …ms]`` chain, so even a
    multi-tool query appears on ONE ``flow`` line. Keeps greppable ``key=value``
    pieces so ``grep flow task=...`` and ``grep flow`` still work while the ``→``
    chain keeps the whole journey readable in the terminal.
    """
    parts = [f"flow task={trace_id}", f"→ llm={llm_ident}"]
    if route_ms is not None:
        parts.append(f"[route {route_ms}ms]")
    if steps:
        for s in steps:
            if s.get("failed"):
                # Non-fatal step failure (unknown MCP/tool) — visible, chain continues.
                parts.append(f"→ ✘ {s.get('tool') or 'unknown'} [FAILED]")
                continue
            if s.get("mcp") and s.get("tool"):
                parts.append(f"→ mcp={s['mcp']}({s.get('mcp_id')}).{s['tool']}")
                if s.get("execute_ms") is not None:
                    parts.append(f"[exec {s['execute_ms']}ms]")
            elif s.get("mcp"):
                parts.append(f"→ mcp={s['mcp']}({s.get('mcp_id')})")
        if len(steps) > 1:
            parts.append(f"({len(steps)} tools)")
    if total_ms is not None:
        parts.append(f"→ done [total {total_ms}ms]")
    else:
        parts.append("→ done")
    if status:
        parts.append(f"status={status}")
    if note:
        parts.append(f"note={note[:240]}")
    logger.info(" ".join(parts))


_ERROR_MARKERS = (
    "zoderror", "invalid criteria", "invalid_type", "invalid_union",
    "invalid input", "required parameter", "is required", "missing required",
    "validation error", "invalid arguments",
    # API-level rejections (e.g. QuickBooks returns HTTP 4xx/5xx as plain text
    # with isError=false): "Error searching invoices: Request failed with status code 400"
    "request failed with status code", "status code 400", "status code 401",
    "status code 403", "status code 422", "status code 500",
    "api error", "faulttype", "unhandled exception",
    # Notion-style rejections (snake_case + explicit field list):
    # 'body failed validation ... body.parent.workspace should be defined'
    "validation_error", "failed validation", "should be defined",
)


def _looks_like_param_error(result: dict) -> bool:
    """Heuristically detect a server-side argument-validation rejection.

    Some MCP servers (notably QuickBooks) return validation failures as plain
    text content with ``isError: false``, so ``isError`` alone is not enough —
    also scan the text for common validation markers.
    """
    if not isinstance(result, dict):
        return False
    if result.get("isError"):
        return True
    for block in result.get("content") or []:
        text = (block or {}).get("text") if isinstance(block, dict) else None
        if not text:
            continue
        low = text.lower()
        if any(marker in low for marker in _ERROR_MARKERS):
            return True
    return False


_MAX_ROUTE_PASSES = 3  # initial route + up to 2 continuation passes
_CONT_SCHEMA_BUDGET = 8000  # schema'd-tool budget shared across MCPs in the checker

# Function words excluded from relevance SCORING only (params always come from
# the full message). Without this, boilerplate-heavy tool descriptions farm +1s
# off 'and/all/under/…' and outrank the tools the request actually means.
_SCORE_STOPWORDS = frozenset({
    "the", "and", "for", "are", "but", "not", "you", "all", "any", "can",
    "had", "her", "was", "one", "our", "out", "his", "has", "him", "how",
    "its", "new", "now", "old", "see", "two", "way", "who", "did", "its",
    "let", "put", "too", "very", "have", "their", "there", "under", "also",
    "into", "this", "that", "with", "from", "your", "they", "been", "were",
    "some", "them", "then", "than", "when", "what", "will", "would", "could",
    "should", "com",
})


def _rel_scorer_factory(message: str, pool: list[dict] | None = None):
    """Relevance-scorer factory shared by stage-B selection and the checker.

    Scores a catalog tool against the user's message tiers: exact word hit in
    the tool name (×6, IDF-gated to ×2 when the word is so common in the pool
    that it cannot discriminate — e.g. 'list' across Gmail's draft/label
    tools), substring in name (×4/×1), owning-integration mention (×3 via the
    optional ``_mcp`` key), prose in description (×1). Plurals normalized.
    ``pool`` enables the IDF gate; without it all name hits weigh ×6.
    """
    q_tokens = {
        t for t in re.findall(r"\w+", message.lower())
        if len(t) > 2 and t not in _SCORE_STOPWORDS
    }

    def _norm(w: str) -> str:
        return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w

    word_sets: list[set[str]] = []
    if pool:
        word_sets = [
            {_norm(w) for w in re.split(r"[-_.\s]+", (t.get("name", "") or "").lower()) if w}
            for t in pool
        ]

    def _word_weight(nt: str) -> int:
        if word_sets:
            df = sum(1 for s in word_sets if nt in s)
            if df > max(2, int(len(word_sets) * 0.3)):
                return 2  # generic within this pool — weak discriminator
        return 6

    def _score(t: dict) -> int:
        name = t.get("name", "") or ""
        name_lower = name.lower()
        name_words = {_norm(w) for w in re.split(r"[-_.\s]+", name_lower) if w}
        mcp_txt = str(t.get("_mcp") or "").lower()
        desc = (t.get("description") or "").lower()
        score = 0
        desc_hits = 0  # cap prose contribution so verbose boilerplate cannot win
        for tok in q_tokens:
            nt = _norm(tok)
            ww = _word_weight(nt)
            if nt in name_words:
                score += ww          # exact word hit in the tool name
            elif tok in name_lower:
                score += min(4, ww)  # substring hit in the tool name
            elif mcp_txt and tok in mcp_txt:
                score += 3           # user named this integration itself
            elif tok in desc and desc_hits < 5:
                score += 1           # prose mention (capped)
                desc_hits += 1
        return score

    return _score


def _rel_rank_key(message: str):
    """Back-compat wrapper: scorer without an IDF pool."""
    return _rel_scorer_factory(message)


_MAX_ENTRY_CHARS = 700  # per-tool prompt cost; oversize schemas get slimmed


def _slim_schema(schema: dict) -> dict:
    """Property-name/type skeleton of an input_schema.

    Keeps exactly what an LLM needs to emit correctly-SHAPED params (which keys
    exist, their types, which are required) at ~10% of the bytes. Live case:
    QuickBooks/Notion mega-schemas let 3 tools eat the whole checker budget,
    pushing send_email/API-post-page into name-only stubs.
    """
    props = schema.get("properties") if isinstance(schema, dict) else None
    return {
        "type": "object",
        "required": (schema.get("required") if isinstance(schema, dict) else None) or [],
        "properties": {
            k: (v.get("type") if isinstance(v, dict) else str(v))
            for k, v in (props or {}).items()
        },
    }


def _pack_tools_context(scored_tools, *, budget: int) -> tuple[list[dict], list[dict]]:
    """Greedily pack relevance-ranked tool entries into ``budget`` chars.

    ``scored_tools`` is a list of pre-built candidate dicts each carrying at
    least ``name``/``description``/``input_schema`` plus any extra keys
    (mcp_id …), already sorted most-relevant-first. Returns ``(detailed,
    brief)``: full-schema entries that fit (oversize schemas slimmed via
    ``_slim_schema``), and cheap name+description stubs for the rest, so
    downstream prompts always receive VALID JSON.
    """
    detailed: list[dict] = []
    brief: list[dict] = []
    used = 0
    for t in scored_tools:
        entry = dict(t)
        entry["input_schema"] = t.get("input_schema") or {}
        entry["description"] = (t.get("description") or "")[:300]
        piece = len(json.dumps(entry, ensure_ascii=False))
        if piece > _MAX_ENTRY_CHARS:
            entry["input_schema"] = _slim_schema(entry["input_schema"])
            entry["schema_slimmed"] = True
            piece = len(json.dumps(entry, ensure_ascii=False))
        if used + piece <= budget:
            detailed.append(entry)
            used += piece
        else:
            stub = {
                k: t.get(k)
                for k in ("mcp_id", "mcp_name", "name")
                if t.get(k) is not None
            }
            stub["description"] = (t.get("description") or "")[:120]
            brief.append(stub)
    return detailed, brief


async def _execute_single_call(
    call: dict,
    *,
    mcps: list,
    message: str,
    client_db,
    cred,
    trace_id: str,
    llm_ident: str,
    fallback_reason: str = "",
) -> dict:
    """Resolve + execute ONE router tool call.

    Returns one of:
      {"kind": "ok", "call", "raw", "execute_ms", "flow_step"}
      {"kind": "step_failed", "status": "no_mcp"|"tool_unavailable",
       "tool", "mcp_name", "mcp_id", "reason"}
    Failures are NON-FATAL: the caller records a failed step and continues the
    remaining calls (partial-failure semantics for multi-tool sequences).
    """
    mcp_id = call.get("mcp_id")
    if not mcp_id:
        mcp_name = call.get("mcp_name")
        if mcp_name:
            match = next((m for m in mcps if m.name.lower() == str(mcp_name).lower()), None)
            if match:
                mcp_id = match.id
    tool_name = call.get("tool_name")
    params = call.get("params") or {}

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
        fallback_msg = fallback_reason or "No matching tool was found for that request."
        logger.info(
            "nlp_chat no_mcp task=%s llm=%s tool=%s reason=%s",
            trace_id, llm_ident, tool_name, fallback_msg[:200],
        )
        return {
            "kind": "step_failed",
            "status": "no_mcp",
            "tool": tool_name,
            "mcp_name": None,
            "mcp_id": None,
            "reason": fallback_msg,
        }
    if not mcp_id:
        mcp_id = mcp.id

    # Resolve the real tool name on this MCP (LLMs sometimes emit REST-style
    # approximations; correct when the normalized form maps to one real tool).
    resolved = _resolve_tool_name(mcp, tool_name)
    if not resolved:
        avail = [t.get("name") for t in _tool_catalog_for(mcp) if t.get("name")]
        logger.info(
            "nlp_chat tool_unavailable task=%s llm=%s mcp=%s(%s) wanted=%s avail=%s",
            trace_id, llm_ident, mcp.name, mcp.id, tool_name, avail[:10],
        )
        return {
            "kind": "step_failed",
            "status": "tool_unavailable",
            "tool": tool_name,
            "mcp_name": mcp.name,
            "mcp_id": mcp.id,
            "reason": (
                f"Tool {tool_name!r} is not available on {mcp.name}. "
                f"Available tools: {avail}"
            ),
        }
    if resolved != tool_name:
        logger.info(
            "nlp_chat tool_corrected task=%s mcp=%s(%s) %r -> %r",
            trace_id, mcp.name, mcp.id, tool_name, resolved,
        )
        tool_name = resolved

    return await _finish_single_call(
        mcp, cred, client_db, tool_name, params, tool_def_lookup=_tool_catalog_for,
        trace_id=trace_id, llm_ident=llm_ident,
    )


async def _finish_single_call(
    mcp,
    cred,
    client_db,
    tool_name: str,
    params: dict,
    *,
    tool_def_lookup,
    trace_id: str,
    llm_ident: str,
) -> dict:
    """Coerce params, execute the tool, run param-repair once if rejected.

    Returns the "ok" outcome dict for _execute_single_call.
    """
    tool_def = next(
        (t for t in tool_def_lookup(mcp) if t.get("name") == tool_name), None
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

    # --- Automatic param repair (one attempt) -------------------------------
    # Some servers reject under-filled args with a validation error (often with
    # isError=false — see _looks_like_param_error). Give the LLM the real
    # input_schema + the server's error and let it fix the arguments, then
    # re-execute once. If the fix requires an ID/value the model cannot know,
    # it must say "unrepairable" instead of hallucinating one.
    if _looks_like_param_error(result):
        first_raw = json.dumps(result, ensure_ascii=False, default=str)
        logger.warning(
            "nlp_chat param_error task=%s mcp=%s(%s) tool=%s params=%s error=%s",
            trace_id, mcp.name, mcp.id, tool_name,
            json.dumps(params, ensure_ascii=False)[:300], first_raw[:300],
        )
        schema_json = json.dumps(
            (tool_def or {}).get("input_schema") or {}, ensure_ascii=False
        )[:2000]
        repair_msgs = [
            {"role": "system", "content": (
                "You are an MCP argument-repair assistant. The previous arguments for a tool "
                "call were rejected by the server. Output ONLY valid JSON: the corrected "
                "top-level arguments object matching the tool's input_schema. If the fix "
                "requires an ID or value you cannot know (a real page/customer/invoice ID, "
                'for example), do NOT invent one — instead output '
                '{"unrepairable": true, "reason": "<what is missing>"}'
            )},
            {"role": "user", "content": (
                f"Tool: {tool_name}\n"
                f"Input schema: {schema_json}\n"
                f"Rejected arguments: {json.dumps(params, ensure_ascii=False)}\n"
                f"Server error: {first_raw[:800]}\n"
                "Return ONLY the corrected top-level arguments JSON object. "
                "If the schema has a 'criteria' field, try a DIFFERENT shape than the rejected one — "
                "e.g. an array of {\"field\", \"value\", \"operator\"} objects, or a plain object mapping "
                "field names to values, whichever the schema and error suggest."
            )},
        ]
        try:
            fixed = await _llm_json(repair_msgs)
            if isinstance(fixed, dict) and fixed.get("unrepairable"):
                logger.warning(
                    "nlp_chat repair_unrepairable task=%s mcp=%s(%s) tool=%s reason=%s",
                    trace_id, mcp.name, mcp.id, tool_name,
                    str(fixed.get("reason"))[:200],
                )
            elif isinstance(fixed, dict) and fixed:
                new_params = _coerce_params_to_schema(
                    fixed, tool_def.get("input_schema") if tool_def else None
                )
                logger.info(
                    "nlp_chat repair task=%s llm=%s mcp=%s(%s) tool=%s old=%s new=%s",
                    trace_id, llm_ident, mcp.name, mcp.id, tool_name,
                    json.dumps(params, ensure_ascii=False)[:200],
                    json.dumps(new_params, ensure_ascii=False)[:200],
                )
                params = new_params
                retry_started = time.monotonic()
                result = await _execute_tool(client_db, mcp, cred, tool_name, params)
                execute_ms = round(execute_ms + (time.monotonic() - retry_started) * 1000, 1)
            else:
                logger.warning(
                    "nlp_chat repair_skipped task=%s tool=%s llm_output=%s",
                    trace_id, tool_name, str(fixed)[:120],
                )
        except ChatError as e:  # noqa: BLE001 — keep the original error result
            logger.warning("nlp_chat repair_failed task=%s tool=%s error=%s", trace_id, tool_name, e)

    raw = json.dumps(result, ensure_ascii=False, default=str)
    logger.info(
        "nlp_chat step task=%s llm=%s mcp=%s(%s) tool=%s params=%s duration_ms=%s result=%s",
        trace_id, llm_ident, mcp.name, mcp.id, tool_name,
        json.dumps(params, ensure_ascii=False, default=str)[:400],
        execute_ms,
        raw[:400],
    )

    return {
        "kind": "ok",
        "call": {"mcp_id": mcp.id, "mcp_name": mcp.name, "tool_name": tool_name, "params": params},
        "raw": raw,
        "execute_ms": execute_ms,
        "flow_step": {"mcp": mcp.name, "mcp_id": mcp.id, "tool": tool_name, "execute_ms": execute_ms},
    }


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

    # --- Stage A: cheap integration selector -------------------------------
    # Shipping every connected MCP's full tool schemas is ~136 KB per call and
    # caused 60-120s provider stalls. Stage A first picks WHICH integrations
    # matter using a compact index (a few KB); only their tools go to stage B.
    selected_mcps = mcps
    routing_mcps = mcps      # scope of the stage-B manifest
    resolvable_mcps = mcps   # everything a step may target (always all connected)
    stage_a_ms = None
    if len(mcps) >= _MCP_SELECT_MIN_MCPS:
        index_blob = json.dumps(_build_mcp_index(mcps), ensure_ascii=False)
        sa_started = time.monotonic()
        try:
            selection = await _llm_json([
                {"role": "system", "content": render_mcp_select_prompt(index_blob)},
                {"role": "user", "content": message},
            ])
            sel_ids: set[int] = set()
            if isinstance(selection, dict):
                for v in selection.get("selected_mcp_ids") or []:
                    try:
                        sel_ids.add(int(v))
                    except (TypeError, ValueError):
                        continue
            valid_ids = {m.id for m in mcps}
            sel_ids &= valid_ids
            # Deterministic safety net: the user's own words outrank the
            # selector. If the message explicitly names a connected
            # integration, force-include it even when the selector dropped it
            # (live case: 'create a notion page' + narrow auto-generated
            # capabilities made the selector skip notionApi).
            msg_lower = message.lower()
            forced_ids = {
                m.id for m in mcps
                if m.id not in sel_ids
                and _identity_in_text(m.name, getattr(m, "provider", ""), msg_lower)
            }
            if forced_ids:
                logger.info(
                    "nlp_chat mcp_select_force_include task=%s forced=%s",
                    trace_id, sorted(forced_ids),
                )
                sel_ids |= forced_ids
            if sel_ids:
                selected_mcps = [m for m in mcps if m.id in sel_ids]
        except ChatError as e:  # noqa: BLE001 — fall back to all connected
            logger.warning(
                "nlp_chat mcp_select_failed task=%s error=%s -- using all %d connected",
                trace_id, e, len(mcps),
            )
        stage_a_ms = round((time.monotonic() - sa_started) * 1000, 1)
        # Routing scope shrinks to the selection, but EVERY connected MCP stays
        # resolvable: continuation passes may target a pre-selected-omitted
        # integration (e.g. Notion dropped by stage A then requested later).
        routing_mcps = selected_mcps
        resolvable_mcps = list(partitioned_mcps["connected"])
        mcps = routing_mcps
        logger.info(
            "nlp_chat mcp_select task=%s llm=%s duration_ms=%s selected=%s of=%d_connected",
            trace_id, llm_ident, stage_a_ms, sorted(m.id for m in mcps),
            len(partitioned_mcps["connected"]),
        )

    # --- Phase 2: focused per-integration tool selection -------------------
    # One SMALL LLM call per selected integration (parallel): pick this MCP's
    # tool(s) for the request with schema-exact params. Structurally prevents
    # the dropped-intent failure of combined mega-prompts.
    planned_calls: list[dict] = []
    skipped_integrations: list[str] = []
    selection_failed_mcps: list[str] = []

    async def _pick_tools_for(mcp):
        all_tools = [t for t in _tool_catalog_for(mcp) if isinstance(t, dict)]
        # Relevance-rank tools against the user's message so the schema budget
        # is spent on the tools the request actually implies. Live case:
        # 'list pending invoices' + QuickBooks' 142-tool/104KB catalog — the
        # old first-9000-chars slice cut the JSON off after update-bill, the
        # selector never saw search_invoices/read_invoice and (correctly,
        # given its input) answered {"tool_calls": []}.
        mcp_identity = f"{mcp.name} {getattr(mcp, 'provider', '') or ''}".strip()
        tagged = [
            {**t, "_mcp": mcp_identity} for t in all_tools if isinstance(t, dict)
        ]
        ranked = sorted(
            tagged, key=_rel_scorer_factory(message, tagged), reverse=True)  # stable: catalog order on ties
        detailed, brief = _pack_tools_context(ranked, budget=_TOOL_SCHEMA_BUDGET)
        tools_json = json.dumps(detailed, ensure_ascii=False)
        others_json = json.dumps(brief, ensure_ascii=False)[:4000]
        sel_msgs = [
            {"role": "system", "content": render_tool_select_prompt(
                mcp.name, mcp.id, tools_json, message, others_json)},
            {"role": "user", "content": message},
        ]
        res = await _llm_json(sel_msgs)
        picks = []
        for c in _normalize_tool_calls(res or {}):
            c["mcp_id"] = mcp.id
            c["mcp_name"] = mcp.name
            picks.append(c)
        logger.info(
            "nlp_chat tool_pick task=%s llm=%s mcp=%s(%s) picked=%d tool(s) "
            "detailed=%d brief=%d",
            trace_id, llm_ident, mcp.name, mcp.id, len(picks), len(detailed), len(brief),
        )
        return picks

    if mcps:
        pick_results = await asyncio.gather(
            *[_pick_tools_for(m) for m in mcps], return_exceptions=True)
        for m, r in zip(mcps, pick_results):
            if isinstance(r, BaseException):
                logger.warning(
                    "nlp_chat tool_select_failed task=%s mcp=%s(%s) error=%s",
                    trace_id, m.name, m.id, repr(r)[:200],
                )
                selection_failed_mcps.append(m.name)
                continue
            if r:
                planned_calls.extend(r)
            else:
                skipped_integrations.append(m.name)

    route: dict = {}
    route_ms = 0

    # --- Legacy combined route: safety net ---------------------------------
    # Runs when (a) any per-integration selector failed, or (b) ALL selectors
    # returned empty (greetings / truly unrelated requests). Preserves the
    # unconnected-integration suggestion UX and corrective-retry behaviour.
    legacy_needed = bool(selection_failed_mcps) or not planned_calls
    system_prompt = ""
    if legacy_needed:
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
            entry = f"- {m.name} (Provider: {m.provider}): {m.description or 'No description'}"
            if m.orchestration_metadata:
                entry += f"\n  Orchestration: {json.dumps(m.orchestration_metadata, ensure_ascii=False)}"
            unconnected_list.append(entry)
        unconnected_str = "\n".join(unconnected_list)

        logger.info(
            "nlp_chat legacy_route_fallback task=%s mcps=%d failed_selectors=%s",
            trace_id, len(mcps), selection_failed_mcps or "-",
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
        route_ms += round((time.monotonic() - route_started) * 1000, 1)
        logger.info(
            "nlp_chat llm_route task=%s llm=%s route_ms=%s raw_route=%s",
            trace_id, llm_ident, route_ms, json.dumps(route, ensure_ascii=False)[:600],
        )

        calls = _normalize_tool_calls(route)
        if not calls:
            reason_txt = route.get("reason") or route.get("message") or ""
            logger.info(
                "nlp_chat no_tool task=%s llm=%s suggested_connection=%s reason=%s",
                trace_id, llm_ident, route.get("suggested_connection"), reason_txt[:200],
            )
            total_ms = round((time.monotonic() - started) * 1000, 1)
            _emit_flow(
                trace_id, llm_ident,
                status="no_tool",
                route_ms=route_ms, total_ms=total_ms,
                note=(
                    f"suggested_connection={route.get('suggested_connection')} "
                    f"reason={reason_txt}"
                ),
            )
            return {
                "reply": reason_txt or "No matching tool was found for that request.",
                "tool_calls": [],
                "tool_results": [],
                "tool_call": None,
                "tool_result": None,
                "suggested_connection": route.get("suggested_connection"),
            }
        planned_calls = calls
    else:
        logger.info(
            "nlp_chat inputs task=%s llm=%s connected=%d selected=%d unconnected=%d "
            "planned_calls=%d skipped=%s",
            trace_id, llm_ident, len(partitioned_mcps["connected"]), len(mcps),
            len(partitioned_mcps["unconnected"]), len(planned_calls),
            skipped_integrations or "-",
        )
        calls = planned_calls

    executed_calls: list[dict] = []
    raw_results: list[str] = []
    flow_steps: list[dict] = []
    replies: list[str] = []

    pending_calls: list[dict] = list(calls)
    passes_used = 0
    failed_steps = 0
    first_failure: dict | None = None
    while pending_calls and passes_used < _MAX_ROUTE_PASSES:
        passes_used += 1
        for call in pending_calls:
            outcome = await _execute_single_call(
                call, mcps=resolvable_mcps, message=message, client_db=client_db, cred=cred,
                trace_id=trace_id, llm_ident=llm_ident,
                fallback_reason=(route.get("reason") or route.get("description") or ""),
            )
            if outcome["kind"] == "step_failed":
                failed_steps += 1
                first_failure = first_failure or {
                    "status": outcome["status"],
                    "reply": outcome["reason"],
                    "suggested_connection": route.get("suggested_connection"),
                }
                flow_steps.append({
                    "mcp": outcome.get("mcp_name"), "mcp_id": outcome.get("mcp_id"),
                    "tool": outcome.get("tool"), "failed": True,
                })
                replies.append(f"❌ {outcome.get('mcp_name') or 'unknown'}."
                               f"{outcome.get('tool')} — {outcome['reason'][:120]}")
                logger.warning(
                    "nlp_chat step_failed task=%s tool=%s reason=%s (continuing)",
                    trace_id, outcome.get("tool"), outcome["reason"][:200],
                )
                continue
            executed_calls.append(outcome["call"])
            raw_results.append(outcome["raw"])
            flow_steps.append(outcome["flow_step"])
            replies.append(f"{outcome['call']['mcp_name']}.{outcome['call']['tool_name']} ✓")
        if passes_used >= _MAX_ROUTE_PASSES:
            break

        # --- Continuation pass: did these results complete the request? ------
        steps_summary = "\n".join(
            f"- {c['mcp_name']}.{c['tool_name']} args="
            f"{json.dumps(c['params'], ensure_ascii=False, default=str)[:250]}"
            f"\n  result={raw_results[i][:400]}"
            for i, c in enumerate(executed_calls)
        )
        # Schema-aware checker: ship relevance-ranked input_schemas (shared
        # budget across ALL resolvable MCPs, round-robin so every integration
        # contributes its best tools). Planned/executed tools are forced in —
        # the checker must be able to re-emit or repair exactly those shapes.
        # Live case: the page-creation call was emitted with title-only
        # params because the checker could not see Notion's API-post-page
        # schema — the created page had no children content.
        all_candidates: list[dict] = []
        for m in resolvable_mcps:
            mcp_identity = f"{m.name} {getattr(m, 'provider', '') or ''}".strip()
            for t in _tool_catalog_for(m):
                if isinstance(t, dict) and t.get("name"):
                    all_candidates.append({
                        "_mcp": mcp_identity,
                        "mcp_id": m.id,
                        "mcp_name": m.name,
                        "name": t.get("name"),
                        "description": t.get("description") or "",
                        "input_schema": t.get("input_schema") or {},
                    })
        score = _rel_scorer_factory(message, all_candidates)
        forced_keys = {
            (int(c.get("mcp_id") or -1), str(c.get("tool_name") or ""))
            for c in list(planned_calls) + executed_calls
            if isinstance(c, dict)
        }
        for e in all_candidates:
            e["_forced"] = (e["mcp_id"], e["name"]) in forced_keys

        groups: dict[int, list[dict]] = {}
        for e in all_candidates:
            groups.setdefault(e["mcp_id"], []).append(e)
        merged: list[dict] = []
        # Round-robin across integrations (strongest first) so one huge
        # catalog cannot starve the others of schema slots.
        rotation = sorted(
            groups.values(),
            key=lambda g: max(score(e) for e in g),
            reverse=True,
        )
        idx = 0
        while any(rotation):
            group = rotation[idx % len(rotation)] if rotation else []
            if group:
                # Forced (planned/executed) tools win their group's next slot;
                # ties break by relevance score.
                best_i = max(range(len(group)), key=lambda i: (
                    bool(group[i]["_forced"]), score(group[i])))
                merged.append(group.pop(best_i))
            idx += 1
            if not any(rotation):
                break
            if idx > 10_000:  # safety against pathological loops
                break
        for e in merged:
            e.pop("_forced", None)
            e.pop("_mcp", None)
        cont_detailed, cont_brief = _pack_tools_context(merged, budget=_CONT_SCHEMA_BUDGET)
        cont_started = time.monotonic()
        try:
            decision = await _llm_json([
                {"role": "system", "content": (
                    "You coordinate tool calls across connected integrations. "
                    "Tools WITH full input schemas:\n"
                    + json.dumps(cont_detailed, ensure_ascii=False)
                    + "\nOther known tools WITHOUT schemas (prefer the schema'd ones; "
                    "if you must use one of these, keep params minimal and sensible):\n"
                    + json.dumps(cont_brief, ensure_ascii=False)[:2000]
                    + "\nUse EXACT tool names; copy each param shape from that tool's "
                    "input_schema EXACTLY (including wrapper keys like 'params' or "
                    "'children' arrays). When the user asked to WRITE/SAVE content into "
                    "something you create, populate the content parameter (e.g. Notion "
                    "'children' paragraph blocks) from earlier results — never create an "
                    "empty artifact."
                )},
                {"role": "user", "content": (
                    f"Original user request: {message}\n\n"
                    f"Tool calls executed so far:\n{steps_summary}\n\n"
                    f"Originally planned tool calls (from routing): "
                    f"{json.dumps(planned_calls, ensure_ascii=False)[:800]}\n\n"
                    'You are the completion checker. Output ONLY valid JSON in exactly '
                    'this shape:\n'
                    '{"action_check": [{"action": "<distinct requested action>", '
                    '"status": "met" | "missing", "evidence": "<executed call that met it>"}], '
                    '"tool_calls": [<exactly the missing calls, if any>]}\n\n'
                    "Rules:\n"
                    "- Enumerate EVERY distinct action the request implies (search/fetch/"
                    "create/write/save/send/email/message/notify ...). One entry each.\n"
                    '- status="met" ONLY when an executed call above actually fulfils it '
                    "(cite the call in evidence). Direction matters: 'send X to <recipient>' "
                    "is satisfied only by a send/deliver tool, never by a search/read tool.\n"
                    "- Every action marked missing MUST have a corresponding entry in "
                    "tool_calls with exact schema-shaped params (values from earlier "
                    "results where applicable).\n"
                    '- NEVER output {"done": true} while any action is "missing".\n'
                )},
            ])
        except ChatError as e:  # noqa: PERF203
            logger.warning("nlp_chat continuation_failed task=%s error=%s", trace_id, e)
            break
        cont_ms = round((time.monotonic() - cont_started) * 1000, 1)

        # Deterministic done-guard: the model may not claim completion while
        # its own checklist reports a missing action.
        done_flag = isinstance(decision, dict) and bool(decision.get("done"))
        missing_actions: list[str] = []
        check_items = decision.get("action_check") if isinstance(decision, dict) else None
        for item in check_items or []:
            if isinstance(item, dict) and str(item.get("status", "")).lower() != "met":
                missing_actions.append(str(item.get("action"))[:120])
        if done_flag and missing_actions:
            logger.warning(
                "nlp_chat continuation_done_overridden task=%s missing_actions=%s",
                trace_id, missing_actions,
            )
            done_flag = False
        logger.info(
            "nlp_chat action_check task=%s pass=%d checked=%d missing=%d%s",
            trace_id, passes_used,
            len(check_items or []), len(missing_actions),
            f" missing_list={missing_actions}" if missing_actions else "",
        )

        if not isinstance(decision, dict) or done_flag:
            logger.info(
                "nlp_chat continuation task=%s pass=%d duration_ms=%s decision=done",
                trace_id, passes_used, cont_ms,
            )
            break
        next_calls = _normalize_tool_calls(decision)
        if not next_calls:
            logger.info(
                "nlp_chat continuation task=%s pass=%d duration_ms=%s decision=no_calls",
                trace_id, passes_used, cont_ms,
            )
            break
        logger.info(
            "nlp_chat continuation task=%s pass=%d duration_ms=%s -> %d more call(s)",
            trace_id, passes_used, cont_ms, len(next_calls),
        )
        pending_calls = next_calls

    total_ms = round((time.monotonic() - started) * 1000, 1)
    status = "partial_failure" if failed_steps else "tool_executed"
    note_parts = []
    if failed_steps:
        note_parts.append(f"{failed_steps} step(s) failed")
    if stage_a_ms is not None:
        note_parts.append(f"stage_a={stage_a_ms}ms")
    note = " ".join(note_parts) or None
    _emit_flow(
        trace_id, llm_ident,
        status=status,
        route_ms=route_ms,
        total_ms=total_ms,
        steps=flow_steps,
        note=note,
    )
    if not executed_calls and first_failure:
        # Nothing succeeded at all — surface the first failure as before.
        return {
            "reply": first_failure["reply"],
            "tool_calls": [],
            "tool_results": [],
            "tool_call": None,
            "tool_result": None,
            "suggested_connection": first_failure.get("suggested_connection"),
        }
    if len(executed_calls) == 1 and not failed_steps:
        reply = f"Tool executed: {executed_calls[0]['mcp_name']} → {executed_calls[0]['tool_name']}."
    else:
        reply = f"Executed {len(executed_calls)} tools:\n" + "\n".join(f"{i}) {r}" for i, r in enumerate(replies, 1))
    return {
        "reply": reply,
        "tool_calls": executed_calls,
        "tool_results": raw_results,
        "tool_call": executed_calls[0] if len(executed_calls) == 1 else executed_calls,
        "tool_result": raw_results[0] if len(raw_results) == 1 else raw_results,
    }
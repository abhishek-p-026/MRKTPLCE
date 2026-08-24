"""Unit tests for the NLP chat routing helpers that fix two real failure modes
seen with the Notion integration:

1. The LLM emits a REST-style tool name (``API-patch-blocks-block_id-children``)
   that doesn't match the MCP's real name (``API-patch-block-children``) → the
   call fails with "Method not found". ``_resolve_tool_name`` corrects it when
   the normalized form maps to exactly one real tool, and refuses to guess on
   ambiguous names.
2. The LLM returns ``{"name": "<mcp>", "tool": "<real tool>"}``; the old
   ``_spec_from`` grabbed ``name`` (the MCP) as the tool name, silently no-op'ing
   the step. The restructure prefers the explicit tool key and treats ``name`` as
   the MCP/integration.
"""
import os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import pytest

from app.models.mcp import MCPServer, MCPTransportType, MCPServerStatus
from app.services.chat import _norm_tool_tokens, _resolve_tool_name, _spec_from


def _notion_mcp():
    """Notion MCP with the real tool-name shapes (mix of short and 'verb-a-noun')."""
    return MCPServer(
        name="notionApi", description="Notion",
        transport_type=MCPTransportType.STDIO,
        server_url_or_cmd="npx @notionhq/notion-mcp-server",
        provider="notionapi", config={}, env_vars={},
        capabilities={"tools": [
            {"name": "API-post-search", "input_schema": {"type": "object"}},
            {"name": "API-get-block-children", "input_schema": {"type": "object"}},
            {"name": "API-patch-block-children", "input_schema": {"type": "object"}},
            {"name": "API-retrieve-a-page", "input_schema": {"type": "object"}},
            {"name": "API-patch-page", "input_schema": {"type": "object"}},
            {"name": "API-move-page", "input_schema": {"type": "object"}},
            {"name": "API-post-page", "input_schema": {"type": "object"}},
            {"name": "API-get-user", "input_schema": {"type": "object"}},
            {"name": "API-get-users", "input_schema": {"type": "object"}},
        ]},
        status=MCPServerStatus.ACTIVE,
    )


# --- _norm_tool_tokens ------------------------------------------------------

def test_norm_strips_api_prefix_path_params_and_singularizes():
    assert _norm_tool_tokens("API-patch-blocks-block_id-children") == _norm_tool_tokens("API-patch-block-children")
    assert _norm_tool_tokens("API-post-pages") == _norm_tool_tokens("API-post-page")
    assert _norm_tool_tokens("API-create-page") == _norm_tool_tokens("API-post-page")


# --- _resolve_tool_name -----------------------------------------------------

def test_resolve_exact_name_passes_through():
    mcp = _notion_mcp()
    assert _resolve_tool_name(mcp, "API-patch-block-children") == "API-patch-block-children"


def test_resolve_corrects_rest_style_hallucination():
    """The exact failure from the live logs: the model called
    API-patch-blocks-block_id-children; the real tool is API-patch-block-children."""
    mcp = _notion_mcp()
    assert _resolve_tool_name(mcp, "API-patch-blocks-block_id-children") == "API-patch-block-children"


def test_resolve_corrects_plural_create_page():
    mcp = _notion_mcp()
    assert _resolve_tool_name(mcp, "API-post-pages") == "API-post-page"
    assert _resolve_tool_name(mcp, "API-create-page") == "API-post-page"


def test_resolve_refuses_to_guess_on_ambiguous_names():
    """API-patch-page and API-move-page both normalize to {patch, page} — never
    guess; return None so the caller surfaces the real names and retries."""
    mcp = _notion_mcp()
    assert _resolve_tool_name(mcp, "API-move-page") == "API-move-page"  # exact still works
    assert _resolve_tool_name(mcp, "API-change-page") is None  # no match -> no guess
    # get-user vs get-users collide on {get, user}; a hallucination that maps there
    # (retrieve->get) must NOT guess between the two.
    assert _resolve_tool_name(mcp, "API-retrieve-user") is None
    # patch-page vs move-page collide on {patch, page} -> no guess
    assert _resolve_tool_name(mcp, "API-update-page") is None


def test_resolve_unknown_returns_none():
    mcp = _notion_mcp()
    assert _resolve_tool_name(mcp, "API-something-unrelated") is None


# --- _spec_from (the name/tool ambiguity fix) -------------------------------

def test_spec_prefers_tool_field_over_name_as_mcp():
    """LLM shape {"name": <mcp>, "tool": <real tool>} — name is the MCP, tool is
    the tool. Old code took name (the MCP) as the tool name (silent no-op)."""
    mcp_id, mcp_name, tool_name, params = _spec_from(
        {"name": "notionApi", "tool": "API-patch-block-children",
         "arguments": {"block_id": "x", "children": []}}
    )
    assert mcp_name == "notionApi"
    assert tool_name == "API-patch-block-children"
    assert params == {"block_id": "x", "children": []}


def test_spec_uses_name_as_qualified_tool_when_no_tool_field():
    """{"name": "Excalidraw:create_view"} — name is a qualified mcp:tool name."""
    mcp_id, mcp_name, tool_name, params = _spec_from(
        {"name": "Excalidraw:create_view", "params": {"x": 1}}
    )
    assert mcp_name == "Excalidraw"
    assert tool_name == "create_view"
    assert params == {"x": 1}


def test_spec_openai_function_shape_still_works():
    mcp_id, mcp_name, tool_name, params = _spec_from(
        {"function": {"name": "send_message", "arguments": '{"to": "919210594831"}'}}
    )
    assert tool_name == "send_message"
    assert params == {"to": "919210594831"}


def test_spec_bare_tool_name():
    mcp_id, mcp_name, tool_name, params = _spec_from({"tool_name": "list_customers", "params": {}})
    assert mcp_name is None
# --- Query-flow trace logging (which LLM / which MCP / which tool per query) ---

import asyncio
import logging

import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

import app.services.nlp.planner as planner
from app.models.client_credential import ClientCredential, generate_client_api_key
from app.models.mcp import MCPServer, MCPTransportType, MCPServerStatus
from app.services import client_mcp_access
from app.services.nlp.routing import _normalize_tool_calls

TRACE_DB_URL = "sqlite+aiosqlite:///:memory:"
trace_engine = create_async_engine(TRACE_DB_URL, echo=False)
TraceSession = async_sessionmaker(bind=trace_engine, expire_on_commit=False)


@pytest_asyncio.fixture(autouse=True)
async def trace_db():
    from app.core.database import Base

    async with trace_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with TraceSession() as session:
        session.add(
            MCPServer(
                name="QuickBooks", description="Accounting",
                transport_type=MCPTransportType.STDIO,
                server_url_or_cmd="npx quickbooks", provider="quickbooks", config={}, env_vars={},
                capabilities={"tools": [
                    {"name": "search_customers", "description": "List customers",
                     "input_schema": {"type": "object", "properties": {"count": {"type": "boolean"}}}},
                    {"name": "search_invoices", "description": "List invoices",
                     "input_schema": {"type": "object", "properties": {"status": {"type": "string"}}}},
                ]},
                status=MCPServerStatus.ACTIVE,
            )
        )
        session.add(
            ClientCredential(
                id=1, client_name="trace-client",
                api_key_raw=generate_client_api_key(), api_key_masked="mrktplc_ck_****",
                user_id=1, is_active=True,
            )
        )
        await session.commit()
    yield
    async with trace_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


class _FakeTools:
    """Replaces the real executor so no MCP process/network runs in the test."""

    async def __call__(self, client_db, mcp, cred, tool_name, params):
        return {"content": [{"type": "text", "text": "Count: 34"}],
                "isError": False, "structured_content": None}


async def _fake_llm_tool(*a, **k):
    return {"tool_call": {"mcp_id": 1, "tool_name": "search_customers", "params": {"count": True}},
            "reason": "Count the customers"}


async def _fake_llm_route(*a, **k):
    """A greeting / no-tool reply, as if the router returned no tool call."""
    return {"tool_call": None, "reason": "greeting, no tool needed", "suggested_connection": None}


@pytest.mark.asyncio
async def test_flow_repairs_rejected_params(trace_db, monkeypatch, caplog):
    """A server-side validation rejection (isError=false, Zod-style text) triggers
    ONE automatic param-repair LLM round-trip and a successful re-execution."""
    cred = ClientCredential(
        id=1, client_name="trace-client",
        api_key_raw=generate_client_api_key(), api_key_masked="mrktplc_ck_****",
        user_id=1, is_active=True,
    )
    async with TraceSession() as session:
        await client_mcp_access.set_mcp_access(session, cred.id, 1, enabled=True)

    calls = {"llm": 0}

    async def _fake_llm(*a, **k):
        calls["llm"] += 1
        if calls["llm"] == 1:  # route: invoices with EMPTY criteria (under-filled)
            return {"tool_calls": [
                {"mcp_id": 1, "tool_name": "search_invoices", "params": {}},
            ], "reason": "list pending invoices"}
        if calls["llm"] == 2:  # repair round-trip: corrected args
            return {"params": {"criteria": [{"field": "Balance", "value": "0", "operator": ">"}]}}
        return {"done": True}  # completion checker: request satisfied

    class _RepairTools:
        """Reject empty params like the real QuickBooks server; accept filled ones."""

        def __init__(self):
            self.executions = []

        async def __call__(self, client_db, mcp, cred, tool_name, params):
            self.executions.append(params)
            inner = (params or {}).get("params") or {}
            if not inner.get("criteria"):
                return {"content": [{"type": "text", "text":
                    'Invalid criteria: [{"code":"invalid_union","message":"Required"}] ZodError'}],
                    "isError": False, "structured_content": None}
            return {"content": [{"type": "text", "text": "3 pending invoices"}],
                    "isError": False, "structured_content": None}

    fake_exec = _RepairTools()
    monkeypatch.setattr(planner, "_llm_json", _fake_llm)
    monkeypatch.setattr(planner, "_execute_tool", fake_exec)

    with caplog.at_level(logging.INFO, logger="app.services.nlp.planner"):
        async with TraceSession() as session:
            result = await planner.nlp_chat(
                session, session, cred, "how many pending invoices", trace_id="repair-1",
            )

    assert calls["llm"] == 3, "route + repair + completion-checker"
    assert len(fake_exec.executions) == 2, "expected original + repaired execution"
    assert fake_exec.executions[1]["params"]["criteria"][0]["field"] == "Balance"
    assert "3 pending invoices" in result["tool_results"][0]
    assert result["tool_calls"][0]["params"]["params"]["criteria"][0]["field"] == "Balance"
    lines = [r.getMessage() for r in caplog.records if "task=repair-1" in r.getMessage()]
    assert any("nlp_chat param_error" in l for l in lines)
    assert any("nlp_chat repair task=" in l for l in lines)
    trace = next((l for l in lines if "flow task=repair-1" in l), "")
    assert "→ done [total " in trace


@pytest.mark.asyncio
async def test_flow_emits_full_flow_and_llm_mcp_tool(trace_db, monkeypatch, caplog):
    cred = ClientCredential(
        id=1, client_name="trace-client",
        api_key_raw=generate_client_api_key(), api_key_masked="mrktplc_ck_****",
        user_id=1, is_active=True,
    )
    async with TraceSession() as session:
        await client_mcp_access.set_mcp_access(session, cred.id, 1, enabled=True)

    monkeypatch.setattr(planner, "_llm_json", _fake_llm_tool)
    monkeypatch.setattr(planner, "_execute_tool", _FakeTools())

    with caplog.at_level(logging.INFO, logger="app.services.nlp.planner"):
        async with TraceSession() as session:
            await planner.nlp_chat(session, session, cred, "how many customers do i have",
                                   trace_id="abc123trace")

    lines = [r.getMessage() for r in caplog.records if "task=abc123trace" in r.getMessage()]
    assert lines, "expected trace lines with the task correlation id"
    joined = "\n".join(lines)

    # Every phase of the query journey is present and correlated.
    assert any("nlp_chat start" in l for l in lines)
    assert any("nlp_chat inputs" in l for l in lines)
    assert any("nlp_chat tool_pick" in l for l in lines)
    assert any("nlp_chat resolve" in l for l in lines)
    assert any("nlp_chat step" in l for l in lines)

    # The summary line captures LLM + MCP(name,id) + tool in one arrowed, grep-able line.
    trace = next((l for l in lines if "flow task=" in l), "")
    assert "flow task=abc123trace" in trace
    assert "→ llm=gemini/gemini-3.7-flash" in trace
    assert "→ mcp=QuickBooks(1).search_customers" in trace
    assert "[route " in trace and "[exec " in trace and "ms" in trace
    assert "→ done [total " in trace and "ms]" in trace


@pytest.mark.asyncio
async def test_flow_emits_no_tool_branch(trace_db, monkeypatch, caplog):
    cred = ClientCredential(
        id=1, client_name="trace-client",
        api_key_raw=generate_client_api_key(), api_key_masked="mrktplc_ck_****",
        user_id=1, is_active=True,
    )
    async with TraceSession() as session:
        await client_mcp_access.set_mcp_access(session, cred.id, 1, enabled=True)

    monkeypatch.setattr(planner, "_llm_json", _fake_llm_route)

    with caplog.at_level(logging.INFO, logger="app.services.nlp.planner"):
        async with TraceSession() as session:
            await planner.nlp_chat(session, session, cred, "hi", trace_id="greet-1")

    lines = [r.getMessage() for r in caplog.records if "task=greet-1" in r.getMessage()]
    assert any("nlp_chat no_tool" in l for l in lines), "no_tool branch must be logged"


def test_salvage_json_handles_fences_trailing_commas_and_prose():
    import json as _json
    from app.services.nlp.llm_client import _salvage_json
    assert _json.loads(_salvage_json('```json\n{"a": 1,}\n```')) == {"a": 1}
    assert _json.loads(_salvage_json('Sure! {"a": [1, 2,]} done')) == {"a": [1, 2]}
    assert _salvage_json('no braces here') is None


@pytest.mark.asyncio
async def test_llm_json_retries_after_malformed_output(monkeypatch):
    """The live Gemini failure: multi-tool route emitted malformed JSON mid-object.
    _llm_json must retry once with a corrective message instead of failing the turn."""
    import app.services.nlp.llm_client as lc

    calls = {"n": 0}

    async def _fake_chat(messages, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            return '{"tool_calls": [{"mcp_id": 4,, "tool_name": "x"}], "reason": "r"}'
        return '{"tool_calls": [{"mcp_id": 4, "tool_name": "x", "params": {}}], "reason": "r"}'

    monkeypatch.setattr(lc, "_llm_chat", _fake_chat)
    out = await lc._llm_json([{"role": "user", "content": "q"}])
    assert calls["n"] == 2
    assert out["tool_calls"][0]["tool_name"] == "x"
def test_normalize_tool_calls_multi_and_single():
    # Multi-intent router output (the new tool_calls array) -> all calls, in order.
    multi = {"tool_calls": [
        {"mcp_id": 4, "tool_name": "search_customers", "params": {"count": True}},
        {"mcp_id": 4, "tool_name": "search_invoices", "params": {"status": "pending"}},
    ], "reason": "count customers and invoices"}
    calls = _normalize_tool_calls(multi)
    assert [c["tool_name"] for c in calls] == ["search_customers", "search_invoices"]
    assert calls[0]["mcp_id"] == 4 and calls[1]["params"] == {"status": "pending"}

    # Single-shape is still recognized as one call.
    single = {"tool_call": {"mcp_id": 4, "tool_name": "search_customers", "params": {}}}
    assert [c["tool_name"] for c in _normalize_tool_calls(single)] == ["search_customers"]

    # OpenAI function-call array shape.
    openai = {"tool_calls": [
        {"function": {"name": "search_customers", "arguments": "{\"count\":true}"}},
        {"function": {"name": "search_invoices", "arguments": "{\"status\":\"pending\"}"}},
    ]}
    assert [c["tool_name"] for c in _normalize_tool_calls(openai)] == ["search_customers", "search_invoices"]

    # "no tool" null reply -> empty.
    assert _normalize_tool_calls({"tool_call": None, "reason": "greeting"}) == []


_multi_calls = {"n": 0}


async def _fake_llm_multi(*a, **k):
    """Router picks TWO tools on the same QuickBooks MCP; checker then says done."""
    _multi_calls["n"] += 1
    if _multi_calls["n"] > 1:
        return {"done": True}
    return {"tool_calls": [
        {"mcp_id": 1, "tool_name": "search_customers", "params": {"count": True}},
        {"mcp_id": 1, "tool_name": "search_invoices", "params": {}},
    ], "reason": "count customers and invoices"}


@pytest.mark.asyncio
async def test_flow_emits_multi_tool_same_mcp(trace_db, monkeypatch, caplog):
    cred = ClientCredential(
        id=1, client_name="trace-client",
        api_key_raw=generate_client_api_key(), api_key_masked="mrktplc_ck_****",
        user_id=1, is_active=True,
    )
    async with TraceSession() as session:
        await client_mcp_access.set_mcp_access(session, cred.id, 1, enabled=True)

    _multi_calls["n"] = 0
    monkeypatch.setattr(planner, "_llm_json", _fake_llm_multi)
    monkeypatch.setattr(planner, "_execute_tool", _FakeTools())

    with caplog.at_level(logging.INFO, logger="app.services.nlp.planner"):
        async with TraceSession() as session:
            result = await planner.nlp_chat(
                session, session, cred, "how many customers and invoices",
                trace_id="multitool1",
            )

    lines = [r.getMessage() for r in caplog.records if "task=multitool1" in r.getMessage()]
    # Every step is logged.
    assert any("nlp_chat step" in l and "search_customers" in l for l in lines)
    assert any("nlp_chat step" in l and "search_invoices" in l for l in lines)

    # The flow line chains BOTH tools on the same MCP.
    trace = next((l for l in lines if "flow task=multitool1" in l), "")
    assert trace.count("→ mcp=QuickBooks(1).") == 2, trace
    assert "search_customers" in trace and "search_invoices" in trace
    assert "(2 tools)" in trace
    assert "→ done [total " in trace

    # Result aggregates both tool_calls / tool_results.
    assert len(result["tool_calls"]) == 2
    assert len(result["tool_results"]) == 2
    assert result["tool_calls"][0]["tool_name"] == "search_customers"
    assert result["tool_calls"][1]["tool_name"] == "search_invoices"

def test_param_error_detector_covers_qb_api_failures():
    from app.services.nlp.planner import _looks_like_param_error
    qb400 = {"content": [{"type": "text", "text":
        "Error searching invoices: Error: Request failed with status code 400"}], "isError": False}
    assert _looks_like_param_error(qb400)  # live-log regression case
    zod = {"content": [{"type": "text", "text": "Invalid criteria: ZodError invalid_union"}], "isError": False}
    assert _looks_like_param_error(zod)
    assert _looks_like_param_error({"isError": True, "content": []})
    clean = {"content": [{"type": "text", "text": "Count: 34"}], "isError": False}
    assert not _looks_like_param_error(clean)


def test_param_error_detector_covers_notion_validation_errors():
    """Live regression: Notion rejects under-specified parent with a 400 JSON body
    returned as text (isError=false) — snake_case 'validation_error' must be caught."""
    from app.services.nlp.planner import _looks_like_param_error
    notion = {"content": [{"type": "text", "text": (
        '{"status":400,"object":"error","code":"validation_error",'
        '"message":"body failed validation. Fix one: body.parent.page_id should be defined, '
        'instead was undefined."}')}], "isError": False}
    assert _looks_like_param_error(notion)


def test_build_mcp_index_shape():
    """Stage-A index: one compact entry per integration, NO tool schemas."""
    from app.services.nlp.manifest import _build_mcp_index
    m = _notion_mcp()
    idx = _build_mcp_index([m])
    assert len(idx) == 1
    entry = idx[0]
    assert entry["mcp_id"] == m.id
    assert entry["name"] == "notionApi"
    assert entry["tools_count"] == 9
    assert "API-post-page" in entry["tools"],         "tool names must be visible to the stage-A selector"
    assert "input_schema" not in entry  # schemas stay out of stage A


async def _seed_extra_mcps():
    """Two more customer-related integrations so len(mcps) crosses the
    stage-A threshold (>2) inside nlp_chat."""
    async with TraceSession() as session:
        session.add(MCPServer(
            id=7, name="Tavily", description="web search for customers",
            transport_type=MCPTransportType.STDIO,
            server_url_or_cmd="npx tavily", provider="tavily", config={}, env_vars={},
            capabilities={"tools": [
                {"name": "tavily_search", "description": "search for customers",
                 "input_schema": {"type": "object",
                                  "properties": {"query": {"type": "string"}}}},
            ]},
            status=MCPServerStatus.ACTIVE,
        ))
        session.add(MCPServer(
            id=8, name="Notionish", description="wiki pages for customers",
            transport_type=MCPTransportType.STDIO,
            server_url_or_cmd="npx notion", provider="notion", config={}, env_vars={},
            capabilities={"tools": [
                {"name": "post_page", "description": "page for customers",
                 "input_schema": {"type": "object", "properties": {}}},
            ]},
            status=MCPServerStatus.ACTIVE,
        ))
        await session.commit()


@pytest.mark.asyncio
async def test_flow_survives_unknown_tool_and_continues(trace_db, monkeypatch, caplog):
    """Live regression (Gmail sequence): the continuation checker invented a tool
    name ('create_page') that no MCP exposes. The failed step must be recorded as
    NON-fatal so remaining valid steps still execute; flow shows partial_failure."""
    cred = ClientCredential(
        id=1, client_name="trace-client",
        api_key_raw=generate_client_api_key(), api_key_masked="mrktplc_ck_****",
        user_id=1, is_active=True,
    )
    async with TraceSession() as session:
        await client_mcp_access.set_mcp_access(session, cred.id, 1, enabled=True)

    calls = {"n": 0}
    cont_msgs = None

    async def _fake_llm(messages, **k):
        nonlocal cont_msgs
        calls["n"] += 1
        if calls["n"] == 1:  # route: one invented tool + one valid tool
            return {"tool_calls": [
                {"mcp_id": 1, "tool_name": "create_page", "params": {}},
                {"mcp_id": 1, "tool_name": "search_customers", "params": {"count": True}},
            ], "reason": "create then count"}
        if calls["n"] == 2:  # continuation checker: request satisfied
            cont_msgs = messages
            return {"done": True}
        return {"done": True}

    monkeypatch.setattr(planner, "_llm_json", _fake_llm)
    executed = []

    class _CountTools:
        async def __call__(self, client_db, mcp, cred, tool_name, params):
            executed.append(tool_name)
            return {"content": [{"type": "text", "text": f"ok:{tool_name}"}],
                    "isError": False, "structured_content": None}

    monkeypatch.setattr(planner, "_execute_tool", _CountTools())

    with caplog.at_level(logging.INFO, logger="app.services.nlp.planner"):
        async with TraceSession() as session:
            result = await planner.nlp_chat(
                session, session, cred, "create page and count customers",
                trace_id="survive-1",
            )

    # The valid step STILL ran even though the first step referenced an unknown tool.
    assert executed == ["search_customers"]
    assert result["reply"].count("❌") == 1 and "create_page" in result["reply"]
    assert len(result["tool_calls"]) == 1  # only the successful call recorded

    lines = [r.getMessage() for r in caplog.records if "task=survive-1" in r.getMessage()]
    assert any("step_failed" in l and "create_page" in l for l in lines)
    trace = next((l for l in lines if "flow task=survive-1" in l), "")
    assert "partial_failure" in trace and "✘ create_page [FAILED]" in trace

    # Continuation checker now receives the FULL routing system prompt
    # (manifest + naming hints) so it stops inventing friendlier names.
    assert cont_msgs is not None
    assert cont_msgs[0]["role"] == "system"
    assert "search_customers" in cont_msgs[0]["content"]  # manifest present
    # The originally-planned calls must be visible to the checker so a dropped
    # action (the live Gmail-sequence bug) gets re-emitted instead of forgotten.
    cont_user = "\n".join(m.get("content", "") for m in cont_msgs)
    assert "Originally planned tool calls" in cont_user
    assert "create_page" in cont_user  # the planned-but-not-yet-executed call


@pytest.mark.asyncio
async def test_flow_continuation_chains_second_pass(trace_db, monkeypatch, caplog):
    """Dependent chaining (the Notion search→create scenario): pass 1 finds an ID,
    the completion checker issues a second pass whose params USE that ID."""
    cred = ClientCredential(
        id=1, client_name="trace-client",
        api_key_raw=generate_client_api_key(), api_key_masked="mrktplc_ck_****",
        user_id=1, is_active=True,
    )
    async with TraceSession() as session:
        await client_mcp_access.set_mcp_access(session, cred.id, 1, enabled=True)

    calls = {"n": 0}

    async def _fake_llm(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:  # pass 1: locate the parent (like API-post-search)
            return {"tool_calls": [
                {"mcp_id": 1, "tool_name": "search_customers", "params": {}},
            ], "reason": "find the parent record"}
        if calls["n"] == 2:  # completion checker: not done -> create using found ID
            return {"tool_calls": [
                {"mcp_id": 1, "tool_name": "search_invoices",
                 "params": {"parent_id": "id-from-step-1"}},
            ], "reason": "create under the located parent"}
        return {"done": True}

    class _ChainTools:
        async def __call__(self, client_db, mcp, cred, tool_name, params):
            if tool_name == "search_customers":
                return {"content": [{"type": "text",
                        "text": '{"id": "id-from-step-1"}'}],
                        "isError": False, "structured_content": None}
            return {"content": [{"type": "text", "text": "created"}],
                    "isError": False, "structured_content": None}

    fake_exec = _ChainTools()
    monkeypatch.setattr(planner, "_llm_json", _fake_llm)
    monkeypatch.setattr(planner, "_execute_tool", fake_exec)

    with caplog.at_level(logging.INFO, logger="app.services.nlp.planner"):
        async with TraceSession() as session:
            result = await planner.nlp_chat(
                session, session, cred, "find parent then create under it", trace_id="chain-1",
            )

    assert calls["n"] == 3, "route + continuation decision + done"
    assert len(result["tool_calls"]) == 2
    assert result["tool_calls"][0]["tool_name"] == "search_customers"
    assert result["tool_calls"][1]["tool_name"] == "search_invoices"
    # The second pass consumed the value produced by the first pass.
    assert result["tool_calls"][1]["params"]["parent_id"] == "id-from-step-1"

    lines = [r.getMessage() for r in caplog.records if "task=chain-1" in r.getMessage()]
    assert any("continuation" in l and "more call(s)" in l for l in lines), \
        "continuation decision must be logged"
    trace = next((l for l in lines if "flow task=chain-1" in l), "")
    assert trace.count("→ mcp=QuickBooks(1).") == 2 and "(2 tools)" in trace

@pytest.mark.asyncio
async def test_empty_picks_fall_back_to_legacy_route(trace_db, monkeypatch, caplog):
    """Former 'hallucinated unavailability' scenario, restructured: the per-MCP
    picker returns EMPTY for a connected integration (equivalent of the old wrong
    'not connected' claim). The pipeline must fall back to the legacy combined
    route, which recovers and executes normally."""
    cred = ClientCredential(
        id=1, client_name="trace-client",
        api_key_raw=generate_client_api_key(), api_key_masked="mrktplc_ck_****",
        user_id=1, is_active=True,
    )
    async with TraceSession() as session:
        await client_mcp_access.set_mcp_access(session, cred.id, 1, enabled=True)

    calls = {"n": 0}

    async def _fake_llm(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:  # picker claims this integration has nothing to offer
            return {"tool_calls": []}
        if calls["n"] == 2:  # legacy combined route recovers with a real call
            return {"tool_calls": [
                {"mcp_id": 1, "tool_name": "search_customers", "params": {"count": True}},
            ], "reason": "Count customers"}
        return {"done": True}  # completion checker

    monkeypatch.setattr(planner, "_llm_json", _fake_llm)
    executed = []

    class _OkTools:
        async def __call__(self, client_db, mcp, cred, tool_name, params):
            executed.append(tool_name)
            return {"content": [{"type": "text", "text": f"ok:{tool_name}"}],
                    "isError": False, "structured_content": None}

    monkeypatch.setattr(planner, "_execute_tool", _OkTools())

    with caplog.at_level(logging.INFO, logger="app.services.nlp.planner"):
        async with TraceSession() as session:
            result = await planner.nlp_chat(
                session, session, cred, "how many customers do I have",
                trace_id="halluc-1",
            )

    assert calls["n"] == 3, "empty pick + legacy fallback + completion checker"
    assert executed == ["search_customers"]
    lines = [r.getMessage() for r in caplog.records if "task=halluc-1" in r.getMessage()]
    assert any("legacy_route_fallback" in l for l in lines), \
        "fallback path must be logged"
    trace = next((l for l in lines if "flow task=halluc-1" in l), "")
    assert "status=tool_executed" in trace


def test_llm_timeout_is_descriptive_and_retried(monkeypatch, caplog):
    """Live regression: httpx ReadTimeout has an EMPTY message, which produced
    blank 'LLM request failed:' logs. Now: descriptive ChatError + one retry."""
    import asyncio
    import httpx as _httpx
    import app.services.nlp.llm_client as lc

    calls = {"n": 0}

    class _FakeClient:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None):
            calls["n"] += 1
            if calls["n"] == 1:
                # httpx timeouts carry an empty message — exactly like production
                raise _httpx.ReadTimeout("")
            resp = type("R", (), {"status_code": 200})()
            resp.json = lambda: {"choices": [{"message": {"content": "{\"ok\": true}"}}]}
            return resp

    monkeypatch.setattr(lc.httpx, "AsyncClient", _FakeClient)

    async def run():
        return await lc._llm_chat([{"role": "user", "content": "q"}], json_mode=True)

    from app.services.nlp.llm_client import ChatError

    async def _runner():
        with caplog.at_level(logging.WARNING, logger="app.services.nlp.llm_client"):
            try:
                await lc._llm_json([{"role": "user", "content": "q"}])
            except lc.ChatError as e:
                raise AssertionError(f"should have recovered on retry: {e}")

    asyncio.run(_runner())
    assert calls["n"] == 2, "timeout must be retried once"
    assert any("llm timeout" in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_stage_a_selects_relevant_mcp_and_slashes_manifest(trace_db, monkeypatch, caplog):
    await _seed_extra_mcps()
    cred = ClientCredential(
        id=1, client_name="trace-client",
        api_key_raw=generate_client_api_key(), api_key_masked="mrktplc_ck_****",
        user_id=1, is_active=True,
    )
    async with TraceSession() as session:
        for mcp_id in (1, 7, 8):
            await client_mcp_access.set_mcp_access(session, cred.id, mcp_id, enabled=True)

    calls = {"n": 0}

    async def _fake_llm(messages, **k):
        calls["n"] += 1
        if calls["n"] == 1:  # stage A: only QuickBooks is relevant here
            return {"selected_mcp_ids": [1]}
        if calls["n"] == 2:  # stage B: normal route against the filtered manifest
            return {"tool_calls": [
                {"mcp_id": 1, "tool_name": "search_customers", "params": {}},
            ], "reason": "count customers"}
        return {"done": True}

    monkeypatch.setattr(planner, "_llm_json", _fake_llm)

    class _OkTools:
        async def __call__(self, client_db, mcp, cred, tool_name, params):
            return {"content": [{"type": "text", "text": f"ok:{tool_name}"}],
                    "isError": False, "structured_content": None}

    monkeypatch.setattr(planner, "_execute_tool", _OkTools())

    with caplog.at_level(logging.INFO, logger="app.services.nlp.planner"):
        async with TraceSession() as session:
            result = await planner.nlp_chat(
                session, session, cred, "how many customers", trace_id="stagea-1",
            )

    assert calls["n"] == 3, "selection + route + completion checker"
    assert result["tool_calls"][0]["tool_name"] == "search_customers"

    lines = [r.getMessage() for r in caplog.records if "task=stagea-1" in r.getMessage()]
    sel = next((l for l in lines if "mcp_select task=" in l), "")
    assert "selected=[1]" in sel, "stage A must log the selected integration"
    inputs = next((l for l in lines if "nlp_chat inputs" in l), "")
    assert "selected=1" in inputs and "planned_calls=1" in inputs, \
        "stage B must be planned from the filtered selection"
    trace = next((l for l in lines if "flow task=stagea-1" in l), "")
    assert "stage_a=" in trace


@pytest.mark.asyncio
async def test_stage_a_failure_falls_back_to_all_mcps(trace_db, monkeypatch, caplog):
    """Selector LLM failure must fall back to ALL connected integrations —
    never worse than single-stage routing."""
    from app.services.nlp.llm_client import ChatError

    await _seed_extra_mcps()
    cred = ClientCredential(
        id=1, client_name="trace-client",
        api_key_raw=generate_client_api_key(), api_key_masked="mrktplc_ck_****",
        user_id=1, is_active=True,
    )
    async with TraceSession() as session:
        for mcp_id in (1, 7, 8):
            await client_mcp_access.set_mcp_access(session, cred.id, mcp_id, enabled=True)

    calls = {"n": 0}

    async def _failing_selector(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ChatError("selector down")
        if calls["n"] == 2:
            return {"tool_calls": [
                {"mcp_id": 1, "tool_name": "search_customers", "params": {}},
            ], "reason": "count customers"}
        return {"done": True}

    monkeypatch.setattr(planner, "_llm_json", _failing_selector)

    class _OkTools2:
        async def __call__(self, client_db, mcp, cred, tool_name, params):
            return {"content": [{"type": "text", "text": f"ok:{tool_name}"}],
                    "isError": False, "structured_content": None}

    monkeypatch.setattr(planner, "_execute_tool", _OkTools2())

    with caplog.at_level(logging.INFO, logger="app.services.nlp.planner"):
        async with TraceSession() as session:
            result = await planner.nlp_chat(
                session, session, cred, "how many customers", trace_id="fallback-1",
            )

    assert result["tool_calls"][0]["tool_name"] == "search_customers"
    lines = [r.getMessage() for r in caplog.records if "task=fallback-1" in r.getMessage()]
    assert any("mcp_select_failed" in l for l in lines), "fallback must be logged"


@pytest.mark.asyncio
async def test_stage_a_force_includes_user_named_integration(trace_db, monkeypatch, caplog):
    """Live regression: the selector dropped notionApi for 'create a notion page'
    because its auto-generated capabilities only mentioned user profiles. When the
    USER's message explicitly names an integration, it is force-included."""
    await _seed_extra_mcps()
    cred = ClientCredential(
        id=1, client_name="trace-client",
        api_key_raw=generate_client_api_key(), api_key_masked="mrktplc_ck_****",
        user_id=1, is_active=True,
    )
    async with TraceSession() as session:
        for mcp_id in (1, 7, 8):
            await client_mcp_access.set_mcp_access(session, cred.id, mcp_id, enabled=True)

    async def _fake_llm(messages, **k):
        # Deterministic dispatch on prompt content (parallel gathers mean the
        # two per-MCP picks can fire in either order).
        sys_content = messages[0]["content"]
        if "integration selector" in sys_content:
            # selector DROPS Notionish(8) despite explicit mention in the request
            return {"selected_mcp_ids": [1]}
        if "Notionish" in sys_content:
            return {"tool_calls": [
                {"tool_name": "post_page", "params": {}},
            ]}
        if "search_customers" in sys_content:
            return {"tool_calls": [
                {"tool_name": "search_customers", "params": {"count": True}},
            ]}
        return {"done": True}  # completion checker

    monkeypatch.setattr(planner, "_llm_json", _fake_llm)

    class _OkTools:
        async def __call__(self, client_db, mcp, cred, tool_name, params):
            return {"content": [{"type": "text", "text": f"created:{tool_name}"}],
                    "isError": False, "structured_content": None}

    monkeypatch.setattr(planner, "_execute_tool", _OkTools())

    # Message explicitly names 'Notionish' -> force-include must rescue id=8.
    with caplog.at_level(logging.INFO, logger="app.services.nlp.planner"):
        async with TraceSession() as session:
            result = await planner.nlp_chat(
                session, session, cred, "create a page in Notionish about customers",
                trace_id="forceincl-1",
            )

    assert result["tool_calls"][0]["tool_name"] == "post_page"

    lines = [r.getMessage() for r in caplog.records if "task=forceincl-1" in r.getMessage()]
    assert any("mcp_select_force_include" in l and "8" in l for l in lines), \
        "force-include must log the rescued integration"
    inputs = next((l for l in lines if "nlp_chat inputs" in l), "")
    assert "connected=3" in inputs or "manifest_tools" in inputs
    sel_log = next((l for l in lines if "mcp_select task=" in l), "")
    assert "selected=[1, 8]" in sel_log


@pytest.mark.asyncio
async def test_omitted_mcp_still_resolvable_in_continuation(trace_db, monkeypatch):
    """Stage A selected only QuickBooks(1); the completion checker may still emit
    a call against Tavily(7) — resolution must succeed via the full connected
    set, not just the routing subset."""
    await _seed_extra_mcps()
    cred = ClientCredential(
        id=1, client_name="trace-client",
        api_key_raw=generate_client_api_key(), api_key_masked="mrktplc_ck_****",
        user_id=1, is_active=True,
    )
    async with TraceSession() as session:
        for mcp_id in (1, 7, 8):
            await client_mcp_access.set_mcp_access(session, cred.id, mcp_id, enabled=True)

    calls = {"n": 0}

    async def _fake_llm(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:  # stage A: select BOTH integrations
            return {"selected_mcp_ids": [1, 7]}
        if calls["n"] == 2:  # stage B route
            return {"tool_calls": [
                {"mcp_id": 1, "tool_name": "search_customers", "params": {}},
            ], "reason": "r"}
        if calls["n"] == 3:  # continuation targets the OMITTED-from-route tavily(7)
            return {"tool_calls": [
                {"mcp_id": 7, "tool_name": "tavily_search", "params": {"query": "x"}},
            ], "reason": "also search"}
        return {"done": True}

    monkeypatch.setattr(planner, "_llm_json", _fake_llm)
    executed = []

    class _Ok3:
        async def __call__(self, client_db, mcp, cred, tool_name, params):
            executed.append((mcp.id, tool_name))
            return {"content": [{"type": "text", "text": f"ok:{tool_name}"}],
                    "isError": False, "structured_content": None}

    monkeypatch.setattr(planner, "_execute_tool", _Ok3())

    async with TraceSession() as session:
        result = await planner.nlp_chat(
            session, session, cred, "count customers and search", trace_id="reach-1",
        )

    assert executed == [(1, "search_customers"), (7, "tavily_search")]
    assert len(result["tool_calls"]) == 2

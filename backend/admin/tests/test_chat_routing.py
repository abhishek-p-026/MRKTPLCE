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
    assert any("nlp_chat llm_route" in l for l in lines)
    assert any("nlp_chat resolve" in l for l in lines)
    assert any("nlp_chat executed" in l for l in lines)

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
"""Real MCP client runtime.

Connects to a registered ``MCPServer`` over stdio or SSE/HTTP using the official
``mcp`` SDK, performs the MCP handshake (``initialize``), and exposes real
``tools/list`` (discover) and ``tools/call`` (invoke) operations.

Sessions are pooled per server id and kept alive across operations: the first
call spawns the transport + session, subsequent calls reuse it (~50ms instead of
re-spawning a process every time). A broken session is torn down and recreated
on the next use.

The spawned stdio environment is sanitized: ``VIRTUAL_ENV`` / ``UV_*`` vars are
stripped so a ``uv run``-launched server does not re-sync its project venv on
every spawn (which added ~2s per call).

Platform-internal servers (``transport_type == platform_internal``) are NOT
handled here — the gateway routes those to the generic provider executor
(``provider_executor``), driven by the server's stored config. Calling this
runtime with a platform-internal server raises ``ValueError``.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shlex
import time
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client

from app.models.mcp import MCPServer, MCPTransportType

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 60.0  # generous enough for npx first-run download of a stdio MCP server


class MCPRuntimeError(Exception):
    """Raised when the MCP runtime cannot complete an operation."""


def _session_context(server: MCPServer):
    """Return an async context manager yielding (read, write) transport streams
    for the given server's transport type."""
    transport = MCPTransportType(server.transport_type)

    if transport == MCPTransportType.PLATFORM_INTERNAL:
        raise MCPRuntimeError(
            "platform_internal servers are not handled by the MCP runtime; "
            "route them to the platform-internal tool provider instead."
        )

    if transport == MCPTransportType.STDIO:
        cmd = server.server_url_or_cmd.strip()
        if not cmd:
            raise MCPRuntimeError("stdio MCP server has no command configured")
        parts = shlex.split(cmd)
        env = {**os.environ, **(server.env_vars or {})}
        # Strip uv activation vars: when the host process was started via `uv run`,
        # VIRTUAL_ENV points at the host project's venv. Leaking it into the spawned
        # MCP server makes `uv run` re-sync that server's project venv on every
        # spawn (~2s/call). The server's own venv (or plain python) should win.
        for _k in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "UV_ACTIVE", "UV_CACHE_DIR"):
            env.pop(_k, None)
        env = {k: v for k, v in env.items() if not k.startswith("UV_")}
        params = StdioServerParameters(command=parts[0], args=parts[1:], env=env)
        return stdio_client(params)

    if transport == MCPTransportType.SSE:
        if not server.server_url_or_cmd:
            raise MCPRuntimeError("sse MCP server has no URL configured")
        return sse_client(server.server_url_or_cmd)

    # "websocket"-tagged entries may actually be modern MCP HTTP servers
    # speaking the streamable HTTP transport (e.g. https://mcp.excalidraw.com).
    if transport == MCPTransportType.WEBSOCKET:
        if not server.server_url_or_cmd:
            raise MCPRuntimeError("websocket MCP server has no URL configured")
        if server.server_url_or_cmd.startswith(("http://", "https://")):
            return streamable_http_client(server.server_url_or_cmd)
        raise MCPRuntimeError(
            "websocket transport expects an http(s) URL (streamable HTTP). "
            "True raw websocket transport is not supported by the runtime."
        )

    raise MCPRuntimeError(f"Unsupported transport type: {transport}")


class _PooledSession:
    """A live transport + ``ClientSession`` kept alive across operations."""

    def __init__(self, server_id: int, ctx, read, write, session: ClientSession):
        self.server_id = server_id
        self.ctx = ctx  # transport context manager (stdio_client / sse_client / ...)
        self.read = read
        self.write = write
        self.session = session
        self.lock = asyncio.Lock()
        self.initialized = False
        self.created_at = time.time()


# Pool keyed by server id. Entries are created lazily, evicted on transport error.
_POOL: dict[int, _PooledSession] = {}
_POOL_CREATE_LOCK = asyncio.Lock()


async def _create_pooled(server: MCPServer) -> _PooledSession:
    """Create (or return an existing) pooled session for ``server``."""
    global _POOL
    async with _POOL_CREATE_LOCK:
        entry = _POOL.get(server.id)
        if entry is not None:
            return entry
        ctx = _session_context(server)
        try:
            read, write = await ctx.__aenter__()
        except Exception:
            await ctx.__aexit__(None, None, None)
            raise
        session = ClientSession(read, write)
        await session.__aenter__()
        entry = _PooledSession(server.id, ctx, read, write, session)
        _POOL[server.id] = entry
        logger.debug("pooled session created for mcp id=%s", server.id)
        return entry


async def _evict_pooled(entry: _PooledSession) -> None:
    """Tear down and remove a pooled session."""
    _POOL.pop(entry.server_id, None)
    try:
        await entry.session.__aexit__(None, None, None)
    except Exception:  # noqa: BLE001
        pass
    try:
        await entry.ctx.__aexit__(None, None, None)
    except Exception:  # noqa: BLE001
        pass
    logger.debug("pooled session evicted for mcp id=%s", entry.server_id)


async def _with_session(server: MCPServer, op, timeout: float = DEFAULT_TIMEOUT):
    """Run ``op(session)`` against a pooled session, creating it on first use.

    ``op`` is an async callable taking a live ``ClientSession``. On any transport
    error the session is evicted and recreated on the next call.
    """
    entry = await _create_pooled(server)
    async with entry.lock:
        try:
            if not entry.initialized:
                await asyncio.wait_for(entry.session.initialize(), timeout=timeout)
                entry.initialized = True
            return await asyncio.wait_for(op(entry.session), timeout=timeout)
        except Exception:
            await _evict_pooled(entry)
            raise


def _normalize_tool(tool) -> dict:
    return {
        "name": tool.name,
        "description": tool.description or "",
        "input_schema": tool.input_schema or {"type": "object", "properties": {}},
    }


async def discover_tools(server: MCPServer, timeout: float = DEFAULT_TIMEOUT) -> dict:
    """Run ``initialize`` + ``tools/list`` and return normalized capabilities."""
    async def _do(session: ClientSession):
        result = await session.list_tools()
        tools = [_normalize_tool(t) for t in (result.tools or [])]
        # Prompts / resources listing is best-effort; many servers don't support them.
        prompts: list[Any] = []
        resources: list[Any] = []
        caps = getattr(session, "server_capabilities", None)
        if caps and getattr(caps, "prompts", None):
            try:
                pr = await session.list_prompts()
                prompts = [p.name for p in (pr.prompts or [])]
            except Exception:  # noqa: BLE001
                pass
        if caps and getattr(caps, "resources", None):
            try:
                rr = await session.list_resources()
                resources = [str(r.uri) for r in (rr.resources or [])]
            except Exception:  # noqa: BLE001
                pass
        return {"tools": tools, "prompts": prompts, "resources": resources}

    return await _with_session(server, _do, timeout=timeout)


async def call_tool(
    server: MCPServer,
    tool_name: str,
    arguments: dict | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """Run ``initialize`` + ``tools/call`` and return a normalized result."""
    async def _do(session: ClientSession):
        result = await session.call_tool(tool_name, arguments or {})
        content_parts = []
        for block in (result.content or []):
            # Each content block is a typed model (TextContent, ImageContent, ...).
            text = getattr(block, "text", None)
            if text is not None:
                content_parts.append({"type": "text", "text": text})
            else:
                content_parts.append({"type": getattr(block, "type", "unknown"), "data": block.model_dump()})
        logger.info(
            "mcp id=%s call_tool=%s args=%s -> %d block(s) isError=%s",
            server.id, tool_name,
            json.dumps(arguments or {}, ensure_ascii=False, default=str)[:300],
            len(content_parts), bool(getattr(result, "is_error", False)),
        )
        return {
            "content": content_parts,
            "isError": bool(getattr(result, "is_error", False)),
            "structured_content": getattr(result, "structured_content", None),
        }

    return await _with_session(server, _do, timeout=timeout)


async def ping(server: MCPServer, timeout: float = 10.0) -> dict:
    """Round-trip ``initialize`` to verify reachability; return latency + caps."""
    start = time.time()
    caps_snapshot: dict = {}

    async def _do(session: ClientSession):
        caps_snapshot["tools"] = []
        sc = getattr(session, "server_capabilities", None)
        if sc and getattr(sc, "tools", None):
            try:
                result = await session.list_tools()
                caps_snapshot["tools"] = [t.name for t in (result.tools or [])]
            except Exception:  # noqa: BLE001
                pass
        return None

    await _with_session(server, _do, timeout=timeout)
    return {
        "status": "healthy",
        "latency_ms": round((time.time() - start) * 1000, 2),
        "capabilities_discovered": caps_snapshot,
    }
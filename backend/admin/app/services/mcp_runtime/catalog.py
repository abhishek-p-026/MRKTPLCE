"""Capability parsing & tool listing / invocation."""
from __future__ import annotations

import json
import logging
import time
from typing import Any

from mcp import ClientSession

from app.models.mcp import MCPServer
from app.models.provider_connection import ProviderConnection

from . import MCPRuntimeError, DEFAULT_TIMEOUT
from .pool import _with_session

logger = logging.getLogger(__name__)


def _normalize_tool(tool) -> dict:
    return {
        "name": tool.name,
        "description": tool.description or "",
        "input_schema": tool.input_schema or {"type": "object", "properties": {}},
    }


async def discover_tools(
    server: MCPServer,
    conn: ProviderConnection | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """Run ``initialize`` + ``tools/list`` and return normalized capabilities.

    ``conn`` is the calling client's ``ProviderConnection`` (if the server
    requires a client-supplied credential) — used to authenticate the
    transport connection.
    """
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

    return await _with_session(server, _do, conn=conn, timeout=timeout)


async def call_tool(
    server: MCPServer,
    tool_name: str,
    arguments: dict | None = None,
    conn: ProviderConnection | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """Run ``initialize`` + ``tools/call`` and return a normalized result.

    ``conn`` is the calling client's ``ProviderConnection`` (if the server
    requires a client-supplied credential) — used to authenticate the
    transport connection.
    """
    async def _do(session: ClientSession):
        started = time.monotonic()
        result = await session.call_tool(tool_name, arguments or {})
        duration_ms = round((time.monotonic() - started) * 1000, 1)
        content_parts = []
        for block in (result.content or []):
            # Each content block is a typed model (TextContent, ImageContent, ...).
            text = getattr(block, "text", None)
            if text is not None:
                content_parts.append({"type": "text", "text": text})
            else:
                content_parts.append({"type": getattr(block, "type", "unknown"), "data": block.model_dump()})
        logger.info(
            "mcp id=%s call_tool=%s args=%s -> %d block(s) isError=%s duration_ms=%s",
            server.id, tool_name,
            json.dumps(arguments or {}, ensure_ascii=False, default=str)[:300],
            len(content_parts), bool(getattr(result, "is_error", False)), duration_ms,
        )
        return {
            "content": content_parts,
            "isError": bool(getattr(result, "is_error", False)),
            "structured_content": getattr(result, "structured_content", None),
        }

    return await _with_session(server, _do, conn=conn, timeout=timeout)


async def ping(
    server: MCPServer,
    conn: ProviderConnection | None = None,
    timeout: float = 10.0,
) -> dict:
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

    await _with_session(server, _do, conn=conn, timeout=timeout)
    return {
        "status": "healthy",
        "latency_ms": round((time.time() - start) * 1000, 2),
        "capabilities_discovered": caps_snapshot,
    }
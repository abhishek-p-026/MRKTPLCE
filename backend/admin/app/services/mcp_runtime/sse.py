"""SSE / streamable-HTTP transport & auth header injection."""
from __future__ import annotations

from contextlib import asynccontextmanager
import httpx
from typing import Any

from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client

from app.models.mcp import MCPServer, MCPTransportType
from app.models.provider_connection import ProviderConnection
from app.services import provider_config

from . import MCPRuntimeError


def _build_auth_headers(server: MCPServer, conn: ProviderConnection | None) -> dict[str, str]:
    """Build the auth header to inject into an sse/streamable-HTTP connection
    from the client's own credential, per ``server.config``:

    - ``api_key``          → ``<auth.header_name>: <auth.header_prefix><key>``
    - ``oauth2_auth_code`` → ``Authorization: Bearer <access_token>`` (header
      name/prefix still overridable via ``auth.header_name``/``header_prefix``)
    - anything else (``none``, or no connection supplied) → no header
    """
    if conn is None:
        return {}
    config = server.config or {}
    scheme = config.get("auth_scheme")
    auth_cfg = config.get("auth") or {}

    if scheme == "api_key":
        header_name = auth_cfg.get("header_name") or "Authorization"
        prefix = auth_cfg.get("header_prefix", "")
        value = provider_config.resolve_api_key_value(conn, config)
    elif scheme == "oauth2_auth_code":
        header_name = auth_cfg.get("header_name") or "Authorization"
        prefix = auth_cfg.get("header_prefix", "Bearer ")
        value = provider_config.resolve_oauth_access_token(conn)
    else:
        return {}

    if not value:
        return {}
    return {header_name: f"{prefix}{value}"}


@asynccontextmanager
async def _streamable_http_with_headers(url: str, headers: dict[str, str] | None):
    """``streamable_http_client`` only accepts a pre-built ``http_client``
    (no ``headers`` kwarg) — build one with the client's auth header attached
    when present, otherwise use the SDK's default client."""
    if not headers:
        async with streamable_http_client(url) as streams:
            yield streams
        return
    async with httpx.AsyncClient(headers=headers) as client:
        async with streamable_http_client(url, http_client=client) as streams:
            yield streams


def _sse_context(server: MCPServer, headers: dict[str, str] | None):
    """Return an async context manager yielding (read, write) for SSE transport."""
    if not server.server_url_or_cmd:
        raise MCPRuntimeError("sse MCP server has no URL configured")
    return sse_client(server.server_url_or_cmd, headers=headers or None)


def _http_context(server: MCPServer, headers: dict[str, str] | None):
    """Return an async context manager yielding (read, write) for streamable HTTP transport."""
    if not server.server_url_or_cmd:
        raise MCPRuntimeError("websocket MCP server has no URL configured")
    if server.server_url_or_cmd.startswith(("http://", "https://")):
        return _streamable_http_with_headers(server.server_url_or_cmd, headers)
    raise MCPRuntimeError(
        "websocket transport expects an http(s) URL (streamable HTTP). "
        "True raw websocket transport is not supported by the runtime."
    )
"""Real MCP client runtime package.

Connects to a registered ``MCPServer`` over stdio or SSE/HTTP using the official
``mcp`` SDK, performs the MCP handshake (``initialize``), and exposes real
``tools/list`` (discover) and ``tools/call`` (invoke) operations.

Sessions are pooled per (server id, client) and kept alive across operations:
the first call spawns the transport + session, subsequent calls reuse it
(~50ms instead of re-spawning a process every time). A broken session is torn
down and recreated on the next use.

The spawned stdio environment is sanitized: ``VIRTUAL_ENV`` / ``UV_*`` vars are
stripped so a ``uv run``-launched server does not re-sync its project venv on
every spawn (which added ~2s per call).

Platform-internal servers (``transport_type == platform_internal``) are NOT
handled here — the gateway routes those to the generic provider executor
(``provider_executor``), driven by the server's stored config. Calling this
runtime with a platform-internal server raises ``ValueError``.

For ``sse``/``websocket`` (streamable HTTP) servers that declare
``config.credentials_fields``, the caller passes the client's own
``ProviderConnection`` so its decrypted credential can be injected as an
auth header on the transport connection (see ``_build_auth_headers``).
Sessions are pooled per ``(server_id, client_credential_id)`` so different
clients' authenticated connections never share a session.
"""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
import time
from typing import Any

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client
from mcp.client.stdio import stdio_client

from app.core.crypto import cipher
from app.models.mcp import MCPServer, MCPTransportType
from app.models.provider_connection import ProviderConnection
from app.services import provider_config

# Define shared exception and constant BEFORE importing submodules so that
# submodules can `from .. import MCPRuntimeError, DEFAULT_TIMEOUT` without
# creating an import cycle (the package module is already in sys.modules).
class MCPRuntimeError(Exception):
    """Raised when the MCP runtime cannot complete an operation."""


DEFAULT_TIMEOUT = 60.0  # generous enough for npx first-run download of a stdio MCP server

logger = logging.getLogger(__name__)

# Import submodules and re-export the public + test-facing API.
# Order matters: stdio, sse are leaves; pool imports them; catalog imports pool.
from . import stdio  # noqa: F401
from . import sse    # noqa: F401
from . import pool   # noqa: F401
from . import catalog  # noqa: F401

# Re-export everything so `from app.services import mcp_runtime` works identically.
# Public API:
from .stdio import (
    _build_auth_env,
    materialize_cred_files,
    remove_cred_files,
    write_oauth_token_file,
    child_owns_refresh_token,
    token_store_paths,
)
from .sse import _build_auth_headers
from .pool import (
    evict_client_session,
    _create_pooled,
    _auth_fingerprint,
)
from .catalog import (
    discover_tools,
    call_tool,
    ping,
)

# Also re-export the exception and timeout for direct access.
__all__ = [
    "MCPRuntimeError",
    "DEFAULT_TIMEOUT",
    "_build_auth_env",
    "materialize_cred_files",
    "remove_cred_files",
    "write_oauth_token_file",
    "child_owns_refresh_token",
    "token_store_paths",
    "_build_auth_headers",
    "evict_client_session",
    "_create_pooled",
    "_auth_fingerprint",
    "discover_tools",
    "call_tool",
    "ping",
]
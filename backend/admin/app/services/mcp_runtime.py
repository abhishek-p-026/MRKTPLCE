"""Real MCP client runtime.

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
import hashlib
import json
import logging
import os
import shlex
import tempfile
import time
from contextlib import asynccontextmanager
from typing import Any

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client

from app.core.crypto import cipher
from app.models.mcp import MCPServer, MCPTransportType
from app.models.provider_connection import ProviderConnection
from app.services import provider_config

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 60.0  # generous enough for npx first-run download of a stdio MCP server


class MCPRuntimeError(Exception):
    """Raised when the MCP runtime cannot complete an operation."""


def _new_stderr_capture():
    """A real file the spawned stdio server can write its stderr into.

    When a local MCP server fails to start (bad command, missing npm package, a
    thrown config error) the reason exists only on its stderr; without capturing
    it the admin sees nothing but a bare stream error and has to dig through
    container logs. It must be a genuine file — the child process is handed the
    fd, so an in-memory object would fail with "fileno".
    """
    return tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace")


def _stderr_tail(fh, max_lines: int = 12, max_bytes: int = 8000) -> str:
    """Read the last few lines the child wrote, without loading a noisy server's
    entire log."""
    if fh is None:
        return ""
    try:
        fh.flush()
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        fh.seek(max(0, size - max_bytes))
        text = fh.read().strip()
    except Exception:  # noqa: BLE001
        return ""
    if not text:
        return ""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return "\n".join(lines[-max_lines:])


async def _await_stderr_tail(fh, wait: float = 2.0) -> str:
    """Read the child's stderr, giving it a moment to flush first.

    A failed spawn surfaces on our read stream ("Connection closed") slightly
    *before* the child has finished writing why it died, so reading immediately
    usually returns nothing. Polls until there is output, capped at ``wait``.
    """
    if fh is None:
        return ""
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        tail = _stderr_tail(fh)
        if tail:
            return tail
        await asyncio.sleep(0.1)
    return _stderr_tail(fh)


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


def _build_auth_env(server: MCPServer, conn: ProviderConnection | None) -> dict[str, str]:
    """Per-client credentials as environment variables, for ``stdio`` servers.

    A local MCP server is a spawned process — it cannot receive an HTTP auth
    header, so each credential field the admin mapped to an ``env`` name is
    decrypted and placed in *that client's own* process environment. Because
    the session pool is keyed by client, two clients of the same server run
    two processes with different credentials and never see each other's data.
    """
    if conn is None:
        return {}
    config = server.config or {}
    if config.get("auth_scheme") in (None, "", "none"):
        return {}

    env = dict(materialize_cred_files(config, conn))
    stored = conn.credentials_encrypted or {}
    for field in provider_config.get_credentials_fields(config):
        name, env_name = field.get("name"), field.get("env")
        if not name:
            continue
        if field.get("file"):
            continue  # handled by materialize_cred_files
        value = stored.get(name) or (stored.get(env_name) if env_name else "") or ""
        if field.get("secret") and isinstance(value, str) and value:
            try:
                value = cipher.decrypt(value)
            except Exception:  # noqa: BLE001
                pass
        if value in (None, ""):
            continue
        if env_name:
            env[env_name] = str(value)
        env[name] = str(value)

    # Results of the OAuth flow the platform ran on the client's behalf. A local
    # server can't be sent through a browser, so it receives what that flow
    # produced: the refresh token it derives access tokens from, the tenant id
    # the provider returned on the callback, and (rarely) a live access token.
    # Each is only emitted when the admin config names an env var for it.
    auth_cfg = config.get("auth") or {}
    oauth_values = {
        auth_cfg.get("refresh_token_env"): provider_config.resolve_oauth_refresh_token(conn),
        auth_cfg.get("access_token_env"): provider_config.resolve_oauth_access_token(conn),
        auth_cfg.get("realm_id_env"): conn.realm_id or "",
    }
    for env_name, value in oauth_values.items():
        if env_name and value:
            env[env_name] = str(value)
    return env


def materialize_cred_files(config: dict, conn: ProviderConnection) -> dict[str, str]:
    """Write per-client credential fields that carry a ``file`` template to disk.

    The spawned server expects the value on disk (e.g. the Gmail server's
    ``gcp-oauth.keys.json`` / ``credentials.json``), not in the environment. The
    decrypted value is written to a ``{client_id}``-scoped path (dir auto-
    created) and ``{env_var: file_path}`` is returned so the caller can hand the
    server the path instead of the raw value. Used lazily on session spawn and
    eagerly at connect time so the files exist before the first tool call.
    """
    env: dict[str, str] = {}
    stored = conn.credentials_encrypted or {}
    client_key = str(conn.client_credential_id)
    for field in provider_config.get_credentials_fields(config):
        name, env_name, file_tmpl = field.get("name"), field.get("env"), field.get("file")
        if not name or not env_name or not file_tmpl:
            continue
        value = stored.get(name, "")
        if field.get("secret") and isinstance(value, str) and value:
            try:
                value = cipher.decrypt(value)
            except Exception:  # noqa: BLE001
                pass
        if value in (None, ""):
            continue
        file_path = str(file_tmpl).replace("{client_id}", client_key)
        directory = os.path.dirname(file_path)
        if directory:
            try:
                os.makedirs(directory, exist_ok=True)
            except OSError as e:  # noqa: PERF203
                logger.warning("could not create cred file dir %s: %s", directory, e)
        try:
            with open(file_path, "w", encoding="utf-8") as fh:
                fh.write(str(value))
        except OSError as e:  # noqa: PERF203
            logger.warning("could not write cred file %s: %s", file_path, e)
            continue
        env[env_name] = file_path
    return env


def remove_cred_files(config: dict, client_credential_id: int) -> None:
    """Delete the per-client credential files a ``file`` template materialized.

    Called on client disconnect so pasted secrets (e.g. Gmail keys/tokens) do
    not linger on disk once the integration is disabled. Also removes the OAuth
    tokens file the platform wrote from ``auth.tokens_file``.
    """
    paths = []
    for field in provider_config.get_credentials_fields(config):
        file_tmpl = field.get("file")
        if file_tmpl:
            paths.append(str(file_tmpl))
    auth_tokens_file = (config.get("auth") or {}).get("tokens_file")
    if auth_tokens_file:
        paths.append(str(auth_tokens_file))
    for file_tmpl in paths:
        path = file_tmpl.replace("{client_id}", str(client_credential_id))
        try:
            if os.path.exists(path):
                os.remove(path)
                logger.debug("removed cred file %s", path)
        except OSError as e:  # noqa: PERF203
            logger.warning("could not remove cred file %s: %s", path, e)


def write_oauth_token_file(conn: ProviderConnection, config: dict) -> None:
    """Write a spawned server's OAuth credentials file from platform-stored tokens.

    After the platform completes the authorization-code exchange on a client's
    behalf, the token lives in ``ProviderConnection.tokens_encrypted`` — but a
    local stdio server (e.g. the GongRzhe Gmail server) authenticates from a
    credentials file on disk instead. This materializes that file
    (``auth.tokens_file``, ``{client_id}``-scoped) so the child self-auths.
    """
    auth_cfg = config.get("auth") or {}
    tokens_file = auth_cfg.get("tokens_file")
    if not tokens_file:
        return
    tokens = conn.tokens_encrypted or {}
    access = tokens.get("access_token")
    if access:
        try:
            access = cipher.decrypt(access)
        except Exception:  # noqa: BLE001
            pass
    refresh = tokens.get("refresh_token")
    if refresh:
        try:
            refresh = cipher.decrypt(refresh)
        except Exception:  # noqa: BLE001
            pass
    if not access:
        return
    expires_ms = 0
    if conn.token_expires_at is not None:
        try:
            expires_ms = int(conn.token_expires_at.timestamp() * 1000)
        except (OverflowError, OSError, ValueError):  # noqa: PERF203
            expires_ms = 0
    payload = {
        "access_token": access,
        "refresh_token": refresh or "",
        "scope": conn.scope or auth_cfg.get("scope", ""),
        "token_type": "Bearer",
        "expiry_date": expires_ms,
    }
    path = str(tokens_file).replace("{client_id}", str(conn.client_credential_id))
    directory = os.path.dirname(path)
    if directory:
        try:
            os.makedirs(directory, exist_ok=True)
        except OSError as e:  # noqa: PERF203
            logger.warning("could not create token file dir %s: %s", directory, e)
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
        logger.debug("wrote oauth token file %s", path)
    except OSError as e:  # noqa: PERF203
        logger.warning("could not write oauth token file %s: %s", path, e)


def child_owns_refresh_token(config: dict) -> bool:
    """True when the refresh token is handed to a spawned server.

    Providers that rotate refresh tokens (Intuit does) invalidate the previous
    one on every refresh, so exactly one party may refresh. Once the child holds
    the token it becomes that party, and the platform must stop refreshing or
    the two will revoke each other's credentials.
    """
    return bool((config.get("auth") or {}).get("refresh_token_env"))


def token_store_paths(server: MCPServer, conn: ProviderConnection | None) -> list[str]:
    """Paths a spawned server persists rotated credentials to, for this client.

    Named by ``auth.token_store_env`` so it stays provider-agnostic; the value
    comes from the admin's env vars with ``{client_id}`` already expanded.
    """
    env_name = ((server.config or {}).get("auth") or {}).get("token_store_env")
    if not env_name:
        return []
    value = _substitute_client_id(server.env_vars, conn).get(env_name)
    return [value] if isinstance(value, str) and value else []


def _substitute_client_id(env_vars: dict, conn: ProviderConnection | None) -> dict[str, str]:
    """Expand ``{client_id}`` in the admin-configured env values.

    Lets an admin give each client its own writable path for servers that
    persist rotated tokens to disk, e.g.
    ``{"QUICKBOOKS_TOKEN_STORE_PATH": "/tmp/qbo/{client_id}.env"}`` — without
    it one client's token refresh would overwrite another's.
    """
    client_id = str(conn.client_credential_id) if conn is not None else "shared"
    return {
        k: (v.replace("{client_id}", client_id) if isinstance(v, str) else v)
        for k, v in (env_vars or {}).items()
    }


def _auth_fingerprint(headers: dict[str, str], env: dict[str, str]) -> str:
    """Stable hash of the resolved credentials, so a pooled session whose
    credential changed underneath it (e.g. an OAuth token refresh) is recreated
    rather than reused with a stale token. Never stores the raw secret."""
    if not headers and not env:
        return ""
    canonical = "\n".join(
        f"{scope}:{k}={v}"
        for scope, items in (("h", headers), ("e", env))
        for k, v in sorted((items or {}).items())
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    digest += _file_fingerprint(env)
    return digest


def _file_fingerprint(env: dict[str, str]) -> str:
    """Hash the contents of credential files the spawned server reads.

    ``env`` maps env vars to paths (``materialize_cred_files`` / OAuth tokens
    files). A local server reads its files once at startup, so if the tokens on
    disk change (e.g. the OAuth callback just wrote ``credentials.json``) the
    pooled session must be recreated or it keeps running with the old state.
    """
    digest = hashlib.sha256()
    for value in env.values():
        if isinstance(value, str) and value.startswith("/") and os.path.exists(value):
            try:
                with open(value, "rb") as fh:
                    digest.update(fh.read())
            except OSError:  # noqa: PERF203
                continue
    return digest.hexdigest()


def _session_context(
    server: MCPServer,
    headers: dict[str, str] | None = None,
    env_extra: dict[str, str] | None = None,
    errlog=None,
):
    """Return an async context manager yielding (read, write) transport streams
    for the given server's transport type.

    ``headers`` authenticates network transports (sse / streamable HTTP);
    ``env_extra`` carries the same client's credentials into a spawned stdio
    process, which has no header channel.
    """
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
        # Per-client credentials win over the admin-wide env vars.
        env = {**os.environ, **(server.env_vars or {}), **(env_extra or {})}
        if "{" in cmd and env_extra:
            sub_ctx = {**env_extra}
            for k, v in list(env_extra.items()):
                sub_ctx[k.lower()] = v
                sub_ctx[k.upper()] = v
            cmd = provider_config._substitute(cmd, sub_ctx)
        parts = shlex.split(cmd)
        # Strip uv activation vars: when the host process was started via `uv run`,
        # VIRTUAL_ENV points at the host project's venv. Leaking it into the spawned
        # MCP server makes `uv run` re-sync that server's project venv on every
        # spawn (~2s/call). The server's own venv (or plain python) should win.
        for _k in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "UV_ACTIVE", "UV_CACHE_DIR"):
            env.pop(_k, None)
        env = {k: v for k, v in env.items() if not k.startswith("UV_")}
        params = StdioServerParameters(command=parts[0], args=parts[1:], env=env)
        return stdio_client(params, errlog=errlog) if errlog is not None else stdio_client(params)

    if transport == MCPTransportType.SSE:
        if not server.server_url_or_cmd:
            raise MCPRuntimeError("sse MCP server has no URL configured")
        return sse_client(server.server_url_or_cmd, headers=headers or None)

    # "websocket"-tagged entries may actually be modern MCP HTTP servers
    # speaking the streamable HTTP transport (e.g. https://mcp.excalidraw.com).
    if transport == MCPTransportType.WEBSOCKET:
        if not server.server_url_or_cmd:
            raise MCPRuntimeError("websocket MCP server has no URL configured")
        if server.server_url_or_cmd.startswith(("http://", "https://")):
            return _streamable_http_with_headers(server.server_url_or_cmd, headers)
        raise MCPRuntimeError(
            "websocket transport expects an http(s) URL (streamable HTTP). "
            "True raw websocket transport is not supported by the runtime."
        )

    raise MCPRuntimeError(f"Unsupported transport type: {transport}")


class _PooledSession:
    """A live transport + ``ClientSession`` kept alive across operations.

    The transport and session context managers are entered and exited inside a
    single dedicated *owner* task (``_owner_loop``). anyio requires the cancel
    scopes those context managers open to be unwound in the same task, and in
    strict LIFO order — entering them from one request task and exiting them
    from another (or out of order, as happens whenever one of several pooled
    sessions is evicted) corrupts the scope stack and leaks a ``CancelledError``
    into whichever coroutine happens to be running. Confining the lifecycle to
    one task makes eviction safe regardless of ordering; callers only ever touch
    ``self.session``, which is safe to drive from any task.
    """

    def __init__(self, key: tuple[int, int], auth_fp: str = ""):
        self.key = key
        self.auth_fp = auth_fp  # fingerprint of the auth headers this session was opened with
        self.session: ClientSession | None = None
        self.lock = asyncio.Lock()
        self.initialized = False
        self.created_at = time.time()
        self.task: asyncio.Task | None = None
        self.ready: asyncio.Future = asyncio.get_running_loop().create_future()
        self.close_event = asyncio.Event()
        # Open stderr capture for stdio servers. A local server usually starts
        # fine and only fails on the first request (the process died right
        # after spawn), so the reason must stay reachable from the operation
        # path too — not just from startup.
        self.errlog = None


# Pool keyed by (server_id, client_credential_id) — 0 for the no-credential
# (admin ping/discover, or auth-less server) case. Entries are created lazily,
# evicted on transport error or when the client's credential changes.
_POOL: dict[tuple[int, int], _PooledSession] = {}
_POOL_CREATE_LOCK = asyncio.Lock()


async def _owner_loop(
    server: MCPServer,
    headers: dict[str, str],
    env_extra: dict[str, str],
    entry: _PooledSession,
) -> None:
    """Own one pooled session's whole lifecycle inside a single task."""
    is_stdio = MCPTransportType(server.transport_type) == MCPTransportType.STDIO
    errlog = _new_stderr_capture() if is_stdio else None
    entry.errlog = errlog
    try:
        async with _session_context(
            server, headers=headers, env_extra=env_extra, errlog=errlog
        ) as (read, write):
            async with ClientSession(read, write) as session:
                entry.session = session
                if not entry.ready.done():
                    entry.ready.set_result(True)
                await entry.close_event.wait()
    except Exception as e:  # noqa: BLE001
        if not entry.ready.done():
            # The spawn failed. Its stderr says why ("npm 404", "missing
            # QUICKBOOKS_CLIENT_ID", …) — surface that instead of a bare
            # stream error the admin can do nothing with.
            details = await _await_stderr_tail(errlog)
            entry.ready.set_exception(
                MCPRuntimeError(f"{e}\n{details}".strip()) if details else e
            )
        else:
            # Transport died mid-life; drop it so the next call reconnects.
            _POOL.pop(entry.key, None)
            logger.debug(
                "pooled session for mcp id=%s client=%s died: %s\n%s",
                entry.key[0], entry.key[1], e, _stderr_tail(errlog),
            )
    finally:
        entry.session = None
        if not entry.ready.done():
            entry.ready.set_exception(MCPRuntimeError("MCP session closed before it became ready"))
        # Left open on purpose: _with_session reads it to explain a failed
        # operation, and closes it once the session is evicted.


async def _create_pooled(server: MCPServer, conn: ProviderConnection | None = None) -> _PooledSession:
    """Create (or return an existing) pooled session for ``server``, keyed also
    by the connecting client so authenticated sessions never leak across clients."""
    global _POOL
    key = (server.id, conn.client_credential_id if conn is not None else 0)
    headers = _build_auth_headers(server, conn)
    env_extra = {
        **_substitute_client_id(server.env_vars, conn),
        **_build_auth_env(server, conn),
    }
    # A server that persists rotated tokens will throw on a missing directory and
    # only log it, losing every rotation from then on — so make the path usable
    # before the process starts.
    for path in token_store_paths(server, conn):
        directory = os.path.dirname(path)
        if directory:
            try:
                os.makedirs(directory, exist_ok=True)
            except OSError as e:  # noqa: PERF203
                logger.warning("could not create token store dir %s: %s", directory, e)
    auth_fp = _auth_fingerprint(headers, env_extra)
    async with _POOL_CREATE_LOCK:
        entry = _POOL.get(key)
        if entry is not None:
            if entry.auth_fp == auth_fp and entry.session is not None:
                return entry
            # Either the client's credential changed under us (an OAuth token
            # refresh, or a reconnect with a new key) so the live session still
            # carries the old header, or the session is already dead. Either
            # way, tear it down and open a fresh one.
            logger.debug("recreating pooled session for mcp id=%s client=%s", key[0], key[1])
            await _evict_pooled(entry)

        entry = _PooledSession(key, auth_fp=auth_fp)
        entry.task = asyncio.create_task(_owner_loop(server, headers, env_extra, entry))
        try:
            await entry.ready
        except Exception:
            entry.close_event.set()
            raise
        _POOL[key] = entry
        logger.debug("pooled session created for mcp id=%s client=%s", key[0], key[1])
        return entry


async def _evict_pooled(entry: _PooledSession) -> None:
    """Tear down and remove a pooled session (safe from any task)."""
    _POOL.pop(entry.key, None)
    entry.close_event.set()
    if entry.task is not None and not entry.task.done():
        try:
            await asyncio.wait_for(asyncio.shield(entry.task), timeout=10.0)
        except Exception:  # noqa: BLE001
            entry.task.cancel()
    entry.session = None
    if entry.errlog is not None:
        try:
            entry.errlog.close()
        except Exception:  # noqa: BLE001
            pass
        entry.errlog = None
    logger.debug("pooled session evicted for mcp id=%s client=%s", entry.key[0], entry.key[1])


async def evict_client_session(mcp_id: int, client_credential_id: int) -> None:
    """Tear down the pooled session for one client of one server.

    Used on client disconnect so the spawned process (and any token store it
    writes) is freed instead of lingering in the pool.
    """
    entry = _POOL.get((mcp_id, client_credential_id))
    if entry is not None:
        await _evict_pooled(entry)


async def _with_session(
    server: MCPServer,
    op,
    conn: ProviderConnection | None = None,
    timeout: float = DEFAULT_TIMEOUT,
):
    """Run ``op(session)`` against a pooled session, creating it on first use.

    ``op`` is an async callable taking a live ``ClientSession``. On any transport
    error the session is evicted and recreated on the next call.
    """
    entry = await _create_pooled(server, conn)
    async with entry.lock:
        session = entry.session
        if session is None:
            await _evict_pooled(entry)
            raise MCPRuntimeError("MCP session closed before the operation could run")
        try:
            if not entry.initialized:
                await asyncio.wait_for(session.initialize(), timeout=timeout)
                entry.initialized = True
            return await asyncio.wait_for(op(session), timeout=timeout)
        except Exception as e:
            # Read the child's stderr before eviction closes it — for a local
            # server that died on spawn this is the only place the real reason
            # (npm 404, missing credential, …) is available.
            details = await _await_stderr_tail(entry.errlog)
            await _evict_pooled(entry)
            if details:
                raise MCPRuntimeError(f"{e}\n{details}".strip()) from e
            raise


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
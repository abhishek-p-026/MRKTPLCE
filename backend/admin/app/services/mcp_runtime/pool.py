"""Session pooling & connection caching."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
from contextlib import asynccontextmanager
from typing import Any

from mcp import ClientSession

from app.models.mcp import MCPServer, MCPTransportType
from app.models.provider_connection import ProviderConnection

from . import MCPRuntimeError, DEFAULT_TIMEOUT
from .stdio import (
    _build_auth_env,
    _substitute_client_id,
    token_store_paths,
    _stdio_context,
    _new_stderr_capture,
    _stderr_tail,
    _await_stderr_tail,
)
from .sse import _build_auth_headers, _sse_context, _http_context

logger = logging.getLogger(__name__)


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
    if conn is not None:
        env_extra["client_id"] = str(conn.client_credential_id)
        env_extra["CLIENT_ID"] = str(conn.client_credential_id)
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


@asynccontextmanager
async def _session_context(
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
        async with _stdio_context(server, env_extra=env_extra, errlog=errlog) as streams:
            yield streams

    elif transport == MCPTransportType.SSE:
        async with _sse_context(server, headers=headers or None) as streams:
            yield streams

    # "websocket"-tagged entries may actually be modern MCP HTTP servers
    # speaking the streamable HTTP transport (e.g. https://mcp.excalidraw.com).
    elif transport == MCPTransportType.WEBSOCKET:
        async with _http_context(server, headers=headers or None) as streams:
            yield streams

    else:
        raise MCPRuntimeError(f"Unsupported transport type: {transport}")
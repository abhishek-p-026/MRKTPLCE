"""stdio transport: subprocess spawning, venv/UV sanitization, OAuth env/file injection.

Handles the per-client environment and credential files for spawned stdio MCP servers.
"""
from __future__ import annotations

import asyncio
import logging
import os
import shlex
import tempfile
import time
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

from app.core.crypto import cipher
from app.models.mcp import MCPServer, MCPTransportType
from app.models.provider_connection import ProviderConnection
from app.services import provider_config

from . import MCPRuntimeError, DEFAULT_TIMEOUT

logger = logging.getLogger(__name__)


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
            import json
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


def _stdio_context(
    server: MCPServer,
    env_extra: dict[str, str] | None = None,
    errlog=None,
):
    """Return an async context manager yielding (read, write) for stdio transport.

    Performs command parsing, env merge + UV sanitization, and
    StdioServerParameters construction.
    """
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
    for part in parts:
        if part.startswith("/workspace"):
            try:
                os.makedirs(part, exist_ok=True)
            except OSError as e:
                logger.warning("could not create tenant workspace dir %s: %s", part, e)
    # Strip uv activation vars: when the host process was started via `uv run`,
    # VIRTUAL_ENV points at the host project's venv. Leaking it into the spawned
    # MCP server makes `uv run` re-sync that server's project venv on every
    # spawn (~2s/call). The server's own venv (or plain python) should win.
    for _k in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "UV_ACTIVE", "UV_CACHE_DIR"):
        env.pop(_k, None)
    env = {k: v for k, v in env.items() if not k.startswith("UV_")}
    params = StdioServerParameters(command=parts[0], args=parts[1:], env=env)
    return stdio_client(params, errlog=errlog) if errlog is not None else stdio_client(params)
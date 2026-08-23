"""Provider config loading, validation, and HTTP-request template rendering.

A ``platform_internal`` MCPServer carries its full provider contract in
``MCPServer.config`` (a JSON document with a ``tools`` list — the canonical
example is the QuickBooks provider config). This module is the single source
of truth for interpreting that config: it validates it, exposes the public
tool catalog, and renders a tool's ``http`` template into a concrete httpx
request ({method, url, params, headers, json_body}) with
``{arg}``/``{realm_id}`` substitution.
"""
from __future__ import annotations

import json
import re
from typing import Any

from app.core.config import settings
from app.core.crypto import cipher
from app.models.mcp import MCPServer
from app.models.provider_connection import ProviderConnection

ALLOWED_AUTH_SCHEMES = {"oauth2_auth_code", "api_key", "none"}

# Matches a single placeholder token like {limit}, {realm_id}, {customer_id}.
# Crucially it does NOT match JSON literal braces like {"to":"..."} — those have
# a quote/colon inside the braces, not a bare identifier — so JSON body templates
# pass through untouched except for their real placeholders.
_PLACEHOLDER = re.compile(r"\{(\w+)\}")


class ProviderConfigError(Exception):
    """Raised when a platform-internal MCPServer's config is missing/invalid."""


def load_provider_config(mcp: MCPServer) -> dict[str, Any]:
    """Validate and return the provider config dict from ``mcp.config``."""
    cfg = dict(mcp.config or {})
    provider = cfg.get("provider") or (mcp.provider if mcp.provider != "custom" else "")
    if not provider:
        raise ProviderConfigError("Provider config is missing 'provider'")
    cfg["provider"] = provider

    auth_scheme = cfg.get("auth_scheme")
    if auth_scheme not in ALLOWED_AUTH_SCHEMES:
        raise ProviderConfigError(
            f"auth_scheme must be one of {sorted(ALLOWED_AUTH_SCHEMES)}, got {auth_scheme!r}"
        )

    auth = cfg.get("auth") or {}
    if auth_scheme == "oauth2_auth_code":
        if not auth.get("authorize_url") or not auth.get("token_url"):
            raise ProviderConfigError(
                "oauth2_auth_code requires auth.authorize_url and auth.token_url"
            )
    elif auth_scheme == "api_key":
        if not auth.get("header_name"):
            raise ProviderConfigError("api_key requires auth.header_name")

    tools = cfg.get("tools")
    if not isinstance(tools, list):
        raise ProviderConfigError("config.tools must be a list")
    for i, t in enumerate(tools):
        if not isinstance(t, dict) or not t.get("name"):
            raise ProviderConfigError(f"tool #{i} missing 'name'")
        http = t.get("http")
        if not isinstance(http, dict) or not http.get("method") or "path" not in http:
            raise ProviderConfigError(f"tool {t.get('name')!r} needs http.method and http.path")

    return cfg


def get_credentials_fields(config: dict) -> list[dict]:
    return list(config.get("credentials_fields") or [])


def get_credentials_field_names(config: dict) -> list[str]:
    return [f.get("name") for f in get_credentials_fields(config) if f.get("name")]


def _resolve_token(conn: ProviderConnection, key: str) -> str:
    enc = (conn.tokens_encrypted or {}).get(key, "")
    if isinstance(enc, str) and enc:
        try:
            return cipher.decrypt(enc)
        except Exception:  # noqa: BLE001
            return ""
    return ""


def resolve_oauth_access_token(conn: ProviderConnection) -> str:
    """Decrypt and return the client's OAuth2 access token, for injecting into
    an outbound request as ``Authorization: Bearer <token>`` (the generic MCP
    runtime uses this for ``auth_scheme == "oauth2_auth_code"``)."""
    return _resolve_token(conn, "access_token")


def resolve_oauth_refresh_token(conn: ProviderConnection) -> str:
    """Decrypt and return the client's OAuth2 refresh token.

    Used to hand a locally spawned (stdio) MCP server the long-lived credential
    it needs, since such a server derives its own access tokens and cannot be
    given a header."""
    return _resolve_token(conn, "refresh_token")


def resolve_api_key_value(conn: ProviderConnection, config: dict) -> str:
    """Decrypt and return the client's api_key credential value, for injecting
    into an outbound request header (platform-internal executor and the
    generic MCP runtime both use this for ``auth_scheme == "api_key"``)."""
    auth_cfg = config.get("auth") or {}
    field = auth_cfg.get("credential_field")
    if not field:
        for f in get_credentials_fields(config):
            if f.get("secret"):
                field = f.get("name")
                break
    if not field:
        return ""
    enc = (conn.credentials_encrypted or {}).get(field, "")
    if isinstance(enc, str) and enc:
        try:
            return cipher.decrypt(enc)
        except Exception:  # noqa: BLE001
            return enc
    return enc or ""


def requires_redirect(config: dict) -> bool:
    return config.get("auth_scheme") == "oauth2_auth_code"


def get_tool_catalog(config: dict) -> list[dict]:
    """Return public MCP-shaped catalog [{name, description, input_schema}] (strips http)."""
    out = []
    for t in config.get("tools") or []:
        out.append({
            "name": t.get("name"),
            "description": t.get("description", ""),
            "input_schema": t.get("input_schema") or {"type": "object", "properties": {}},
        })
    return out


def get_tool(config: dict, tool_name: str) -> dict | None:
    for t in config.get("tools") or []:
        if t.get("name") == tool_name:
            return t
    return None


def _resolve_redirect_uri(config: dict) -> str:
    return config.get("redirect_uri") or settings.PROVIDER_OAUTH_REDIRECT_URI


def get_environment_base_url(config: dict, environment: str, conn: ProviderConnection) -> str:
    """Resolve the base URL for a connection's environment, substituting {realm_id} etc."""
    envs = config.get("environments") or []
    env_name = environment or config.get("default_environment") or ""
    base_template = ""
    if envs:
        if len(envs) == 1:
            base_template = envs[0].get("base_url", "")
        else:
            for e in envs:
                if e.get("name") == env_name:
                    base_template = e.get("base_url", "")
                    break
            if not base_template and envs:
                base_template = envs[0].get("base_url", "")
    # Fallback to top-level base_url on MCPServer (informational) if no environments.
    if not base_template:
        base_template = config.get("base_url") or ""
    return _substitute(base_template, _context({}, conn, config))


def _context(arguments: dict, conn: ProviderConnection | None, config: dict) -> dict:
    """Merge tool arguments + connection context for template substitution.

    Available to every template: all tool `arguments` (by name) plus the
    connection's `realm_id` / `environment` plus the connection's NON-SECRET
    credential values (e.g. a `phone_number_id` that appears in a base_url).
    Secret credentials (API keys, tokens, client secrets) are NEVER placed in
    the substitution context — the executor injects those into headers directly.
    """
    ctx: dict[str, Any] = {}
    if arguments:
        for k, v in arguments.items():
            ctx[k] = v if not isinstance(v, (dict, list)) else json.dumps(v)
    if conn is not None:
        ctx["realm_id"] = conn.realm_id or ""
        ctx["environment"] = conn.environment or config.get("default_environment") or ""
        secret_names = {
            f.get("name") for f in get_credentials_fields(config) if f.get("secret")
        }
        for k, v in (conn.credentials_encrypted or {}).items():
            if k in secret_names:
                continue  # never substitute secret credentials
            # Non-secret credentials are stored plaintext; expose their value.
            if isinstance(v, (dict, list)):
                ctx[k] = json.dumps(v)
            elif isinstance(v, str) and v.startswith("gAAAAA"):
                # Defensive: a value that looks like a Fernet token is a secret — skip.
                continue
            else:
                ctx[k] = v
    return ctx


def _substitute(template: str, ctx: dict) -> str:
    """Replace ``{identifier}`` placeholders with their context values.

    Missing keys resolve to an empty string (matches the old SafeDict behavior).
    Only bare ``{word}`` tokens are replaced, so literal JSON braces such as
    ``{"to":"..."}`` are left intact — only their real placeholders like
    ``{to}`` are filled in.
    """
    if not isinstance(template, str) or "{" not in template:
        return template
    return _PLACEHOLDER.sub(lambda m: str(ctx.get(m.group(1), "")), template)


def render_http(
    tool: dict, arguments: dict | None, conn: ProviderConnection, config: dict
) -> dict[str, Any]:
    """Render a tool's http template into {method, url, params, headers, json_body}.

    Applies {arg}/{realm_id} substitution, merges auth.extra_query into params,
    and resolves the full URL from the environment base_url + http.path. Does
    NOT add the Authorization header — the executor does that (it has the token).
    """
    arguments = arguments or {}
    http = tool.get("http") or {}
    ctx = _context(arguments, conn, config)

    base = get_environment_base_url(config, conn.environment if conn else "", conn)
    path = _substitute(http.get("path", "") or "", ctx)
    url = (base.rstrip("/") + "/" + path.lstrip("/")) if path else base.rstrip("/")
    if not url:
        url = base

    params: dict[str, Any] = {}
    for k, v in (http.get("query") or {}).items():
        params[k] = _substitute(str(v), ctx)
    # Merge provider-wide extra_query (e.g. minorversion=70) into every call.
    for k, v in (config.get("auth", {}).get("extra_query") or {}).items():
        params.setdefault(k, v)

    headers: dict[str, str] = {}
    for k, v in (http.get("headers") or {}).items():
        headers[k] = _substitute(str(v), ctx)

    json_body: Any = None
    body = http.get("body")
    if body is not None:
        if isinstance(body, str):
            rendered = _substitute(body, ctx)
            # Try to parse as JSON for structured bodies; fall back to raw string.
            try:
                json_body = json.loads(rendered)
            except (ValueError, TypeError):
                # If the body referenced an object/dict arg directly (e.g. "{body}"),
                # substitute the raw argument value instead.
                if body.strip() == "{body}" and isinstance(arguments.get("body"), (dict, list)):
                    json_body = arguments["body"]
                else:
                    json_body = rendered
        elif isinstance(body, (dict, list)):
            # Object template: {"parent": "{parent}", "properties": "{properties}"}.
            # Substitute each placeholder with its raw value and OMIT keys whose
            # placeholder resolves to empty, so optional fields don't emit invalid JSON.
            if (
                isinstance(body, dict)
                and body
                and all(isinstance(v, str) and re.fullmatch(r"\{\w+\}", v) for v in body.values())
            ):
                built: dict[str, Any] = {}
                for k, ph in body.items():
                    name = ph[1:-1]
                    val = ctx.get(name)
                    if val == "" or val is None:
                        continue
                    # ctx holds json.dumps'd dict/list values — restore the native object.
                    if isinstance(arguments.get(name), (dict, list)):
                        val = arguments[name]
                    built[k] = val
                json_body = built if built else None
            else:
                json_body = body

    method = (http.get("method") or "GET").upper()
    return {"method": method, "url": url, "params": params, "headers": headers, "json_body": json_body}